
import json
import sqlite3

from datetime import datetime, timezone
from pathlib import Path
from io import BytesIO
from urllib.parse import unquote
from xml.sax.saxutils import escape

import pandas as pd

from flask import (
    Flask,
    render_template,
    jsonify,
    send_file,
    request
)

from monitor import connect_server, execute_command

from service_manager import (
    SERVICE_CATALOG,
    check_services,
    manage_service
)

from service_management.service_installer import install_service

from service_management.service_logger import (
    initialize_service_logger,
    log_service_action,
    get_service_history
)


# ==================================================
# APPLICATION CONFIGURATION
# ==================================================

app = Flask(__name__)

BASE_DIR = Path(__file__).resolve().parent
REPORT_DIR = BASE_DIR / "reports"

CSV_FILE = REPORT_DIR / "health_report.csv"
DB_FILE = REPORT_DIR / "health_history.db"
SERVERS_FILE = BASE_DIR / "servers.txt"
KEY_FILE = BASE_DIR / "cloud.pem"

AUDIT_LOG = (
    BASE_DIR
    / "logs"
    / "service_actions.jsonl"
)


# ==================================================
# SERVICE HISTORY DATABASE INITIALIZATION
# ==================================================

try:
    initialize_service_logger()

    app.logger.info(
        "Service history database initialized."
    )

except Exception:

    app.logger.exception(
        "Unable to initialize service history database."
    )


# ==================================================
# SERVER CONFIGURATION
# ==================================================

def get_registered_servers():

    if not SERVERS_FILE.exists():
        return set()

    with open(
        SERVERS_FILE,
        "r",
        encoding="utf-8"
    ) as file:

        return {
            line.strip()
            for line in file
            if line.strip()
            and not line.strip().startswith("#")
        }


# ==================================================
# LEGACY JSONL AUDIT LOG
# ==================================================

def write_service_audit(
    server,
    service,
    action,
    result
):

    AUDIT_LOG.parent.mkdir(
        parents=True,
        exist_ok=True
    )

    record = {
        "timestamp": datetime.now(
            timezone.utc
        ).isoformat(),

        "server": server,
        "service": service,
        "action": action,
        "result": result
    }

    with open(
        AUDIT_LOG,
        "a",
        encoding="utf-8"
    ) as file:

        file.write(
            json.dumps(record) + "\n"
        )


# ==================================================
# SERVICE ACTION LOGGING
# ==================================================

def record_service_action(
    server,
    service,
    action,
    previous_status=None,
    final_status=None,
    success=False,
    message=""
):

    # Save operation to SQLite.

    try:

        log_service_action(
            server_ip=server,
            service_name=service,
            action=action,
            previous_status=previous_status,
            final_status=final_status,
            success=success,
            message=message
        )

    except Exception:

        app.logger.exception(
            "Unable to save SQLite service history."
        )

    # Retain the existing JSONL audit log.

    try:

        write_service_audit(
            server,
            service,
            action,
            "SUCCESS" if success else "FAILED"
        )

    except Exception:

        app.logger.exception(
            "Unable to save JSONL service audit."
        )


# ==================================================
# DASHBOARD
# ==================================================

@app.route("/")
def dashboard():

    if not CSV_FILE.exists():

        return (
            "Health report not found. "
            "Run python main.py first.",
            404
        )

    df = pd.read_csv(
        CSV_FILE
    ).fillna("")

    required_columns = [
        "Server",
        "Overall Status"
    ]

    for column in required_columns:

        if column not in df.columns:

            return (
                f"Required report column missing: {column}",
                500
            )

    servers = df.to_dict(
        orient="records"
    )

    total = len(df)

    statuses = (
        df["Overall Status"]
        .astype(str)
        .str.upper()
    )

    healthy = int(
        (statuses == "HEALTHY").sum()
    )

    warning = int(
        (statuses == "WARNING").sum()
    )

    critical = int(
        (statuses == "CRITICAL").sum()
    )

    failed = int(
        (statuses == "FAILED").sum()
    )

    availability = (
        healthy / total * 100
        if total else 0
    )

    last_scan = (
        df["Last Scan"].max()
        if total and "Last Scan" in df.columns
        else "Not available"
    )

    return render_template(
        "index.html",
        servers=servers,
        total=total,
        healthy=healthy,
        warning=warning,
        critical=critical,
        failed=failed,
        availability=availability,
        last_scan=last_scan
    )


# ==================================================
# SERVER INVESTIGATION
# ==================================================

@app.route("/investigate/<path:server>")
def investigate(server):

    server = unquote(server)

    if server not in get_registered_servers():

        return jsonify({
            "error": "Unregistered server"
        }), 403

    ssh = None

    try:

        ssh = connect_server(
            server,
            "ubuntu",
            str(KEY_FILE)
        )

        disk = execute_command(
            ssh,
            "du -x -h / --max-depth=1 "
            "2>/dev/null | sort -hr | head -10"
        )

        files = execute_command(
            ssh,
            "find / -xdev -type f "
            "-size +100M 2>/dev/null | head -20"
        )

        logs = execute_command(
            ssh,
            "tail -20 /var/log/syslog 2>/dev/null"
        )

        return jsonify({
            "disk": disk,
            "files": files,
            "logs": logs
        })

    except Exception:

        app.logger.exception(
            "Investigation failed."
        )

        return jsonify({
            "error": "Unable to complete server investigation."
        }), 500

    finally:

        if ssh:
            ssh.close()


# ==================================================
# SERVICE CHECK API
# ==================================================

@app.route(
    "/api/services/check",
    methods=["POST"]
)
def check_server_services():

    data = request.get_json(
        silent=True
    )

    if not isinstance(data, dict):

        return jsonify({
            "error": "Invalid JSON request."
        }), 400

    server = data.get("server")
    selected_services = data.get("services")

    # Validate registered server.

    if (
        not isinstance(server, str)
        or server not in get_registered_servers()
    ):

        return jsonify({
            "error": "Unregistered or invalid server."
        }), 403

    # Validate selected services.

    if (
        not isinstance(selected_services, list)
        or not selected_services
        or len(selected_services) > len(SERVICE_CATALOG)
        or not all(
            isinstance(service, str)
            for service in selected_services
        )
        or len(selected_services) != len(set(selected_services))
    ):

        return jsonify({
            "error": "Select valid services to check."
        }), 400

    unsupported = [
        service
        for service in selected_services
        if service not in SERVICE_CATALOG
    ]

    if unsupported:

        return jsonify({
            "error": "One or more selected services are unsupported."
        }), 400

    ssh = None

    try:

        ssh = connect_server(
            server,
            "ubuntu",
            str(KEY_FILE)
        )

        results = check_services(
            ssh,
            selected_services
        )

        return jsonify({
            "server": server,
            "results": results
        })

    except Exception:

        app.logger.exception(
            "Linux service check failed for %s",
            server
        )

        return jsonify({
            "error": "Unable to check services on this server."
        }), 502

    finally:

        if ssh:
            ssh.close()


# ==================================================
# SERVICE START / STOP / RESTART API
# ==================================================

@app.route(
    "/api/services/manage",
    methods=["POST"]
)
@app.route(
    "/api/services/action",
    methods=["POST"]
)
def manage_server_service():

    data = request.get_json(
        silent=True
    )

    if not isinstance(data, dict):

        return jsonify({
            "success": False,
            "error": "Invalid JSON request."
        }), 400

    server = data.get("server")
    service_id = data.get("service")
    action = data.get("action")
    confirmed = data.get("confirmed")

    # Validate server.

    if (
        not isinstance(server, str)
        or server not in get_registered_servers()
    ):

        return jsonify({
            "success": False,
            "error": "Unregistered or invalid server."
        }), 403

    # Validate service.

    if (
        not isinstance(service_id, str)
        or service_id not in SERVICE_CATALOG
    ):

        return jsonify({
            "success": False,
            "error": "Unsupported service."
        }), 400

    # Validate action.

    allowed_actions = {
        "start",
        "stop",
        "restart"
    }

    if action not in allowed_actions:

        return jsonify({
            "success": False,
            "error": "Unsupported service action."
        }), 400

    # Require explicit confirmation.

    if confirmed is not True:

        return jsonify({
            "success": False,
            "error": "Confirmation is required."
        }), 400

    # Protect remote SSH access.

    if (
        service_id == "ssh"
        and action in {"stop", "restart"}
    ):

        return jsonify({
            "success": False,
            "error": (
                "Stopping or restarting SSH remotely is blocked."
            )
        }), 400

    ssh = None
    previous_status = "UNKNOWN"

    try:

        ssh = connect_server(
            server,
            "ubuntu",
            str(KEY_FILE)
        )

        # Get the previous status.

        previous_results = check_services(
            ssh,
            [service_id]
        )

        if (
            isinstance(previous_results, list)
            and previous_results
        ):

            previous_status = previous_results[0].get(
                "status",
                "UNKNOWN"
            )

        elif isinstance(previous_results, dict):

            item = previous_results.get(
                service_id,
                {}
            )

            if isinstance(item, dict):

                previous_status = item.get(
                    "status",
                    "UNKNOWN"
                )

        # Perform the operation.

        result = manage_service(
            ssh,
            service_id,
            action
        )

        success = bool(
            result.get("success", False)
        )

        final_status = result.get(
            "status",
            "UNKNOWN"
        )

        message = result.get(
            "message",
            "Service operation completed."
        )

        # Record operation.

        record_service_action(
            server,
            service_id,
            action,
            previous_status=previous_status,
            final_status=final_status,
            success=success,
            message=message
        )

        return jsonify({
            "success": success,
            "server": server,
            "service": service_id,
            "action": action,
            "previous_status": previous_status,
            "final_status": final_status,
            "result": result,
            "message": message
        }), 200 if success else 502

    except ValueError as error:

        record_service_action(
            server,
            service_id,
            action,
            previous_status=previous_status,
            final_status="REJECTED",
            success=False,
            message=str(error)
        )

        return jsonify({
            "success": False,
            "error": str(error)
        }), 400

    except Exception:

        app.logger.exception(
            "Service action failed: %s | %s | %s",
            server,
            service_id,
            action
        )

        record_service_action(
            server,
            service_id,
            action,
            previous_status=previous_status,
            final_status="ERROR",
            success=False,
            message="Service operation failed."
        )

        return jsonify({
            "success": False,
            "error": (
                "Service operation failed. "
                "Check application logs."
            )
        }), 502

    finally:

        if ssh:
            ssh.close()


# ==================================================
# SERVICE INSTALLATION API
# ==================================================

@app.route(
    "/api/services/install",
    methods=["POST"]
)
def install_server_service():

    data = request.get_json(
        silent=True
    )

    if not isinstance(data, dict):

        return jsonify({
            "success": False,
            "error": "Invalid JSON request."
        }), 400

    server = data.get("server")
    service_id = data.get("service")
    confirmed = data.get("confirmed")

    # Validate server.

    if (
        not isinstance(server, str)
        or server not in get_registered_servers()
    ):

        return jsonify({
            "success": False,
            "error": "Unregistered or invalid server."
        }), 403

    # Validate service.

    if (
        not isinstance(service_id, str)
        or service_id not in SERVICE_CATALOG
    ):

        return jsonify({
            "success": False,
            "error": "Unsupported service."
        }), 400

    # Require explicit confirmation.

    if confirmed is not True:

        return jsonify({
            "success": False,
            "error": "Installation confirmation is required."
        }), 400

    try:

        result = install_service(
            server_ip=server,
            service_name=service_id,
            confirmed=True,
            key_path=str(KEY_FILE)
        )

        success = bool(
            result.get("success", False)
        )

        final_status = result.get(
            "status",
            "UNKNOWN"
        )

        message = result.get(
            "message",
            "Installation operation completed."
        )

        record_service_action(
            server,
            service_id,
            "install",
            previous_status="UNKNOWN",
            final_status=final_status,
            success=success,
            message=message
        )

        return jsonify({
            "success": success,
            "server": server,
            "service": service_id,
            "action": "install",
            "result": result,
            "message": message
        }), 200 if success else 502

    except ValueError as error:

        record_service_action(
            server,
            service_id,
            "install",
            previous_status="UNKNOWN",
            final_status="REJECTED",
            success=False,
            message=str(error)
        )

        return jsonify({
            "success": False,
            "error": str(error)
        }), 400

    except Exception:

        app.logger.exception(
            "Service installation failed: %s | %s",
            server,
            service_id
        )

        record_service_action(
            server,
            service_id,
            "install",
            previous_status="UNKNOWN",
            final_status="ERROR",
            success=False,
            message="Service installation failed."
        )

        return jsonify({
            "success": False,
            "error": (
                "Installation failed. "
                "Check application logs."
            )
        }), 502


# ==================================================
# SERVICE HISTORY API
# ==================================================

@app.route(
    "/api/services/history",
    methods=["GET"]
)
def service_history():

    server = request.args.get("server")

    if (
        server
        and server not in get_registered_servers()
    ):

        return jsonify({
            "error": "Unregistered server."
        }), 403

    try:

        history = get_service_history(
            server_ip=server,
            limit=100
        )

        records = []

        for item in history:

            if isinstance(item, dict):

                records.append(item)

            elif hasattr(item, "keys"):

                records.append(dict(item))

            else:

                records.append(vars(item))

        return jsonify({
            "success": True,
            "history": records
        })

    except Exception:

        app.logger.exception(
            "Unable to retrieve service history."
        )

        return jsonify({
            "success": False,
            "error": "Unable to retrieve service history."
        }), 500


# ==================================================
# AVAILABLE SERVICES API
# ==================================================

@app.route(
    "/api/services",
    methods=["GET"]
)
def get_services():

    services = [
        {
            "id": service_id,
            "name": details["label"]
        }
        for service_id, details in SERVICE_CATALOG.items()
    ]

    return jsonify(services)


# ==================================================
# SERVER HISTORY API
# ==================================================

@app.route("/api/history/<path:server>")
def server_history(server):

    server = unquote(server)

    if server not in get_registered_servers():

        return jsonify({
            "error": "Unregistered server"
        }), 403

    if not DB_FILE.exists():

        return jsonify({
            "error": "Database not found"
        }), 404

    try:

        with sqlite3.connect(DB_FILE) as connection:

            connection.row_factory = sqlite3.Row

            rows = connection.execute("""
                SELECT
                    scan_time,
                    cpu_usage,
                    memory_usage,
                    disk_usage,
                    overall_status
                FROM server_health
                WHERE server = ?
                ORDER BY scan_time DESC
                LIMIT 30
            """, (server,)).fetchall()

        history = [
            dict(row)
            for row in reversed(rows)
        ]

        return jsonify(history)

    except Exception:

        app.logger.exception(
            "History retrieval failed."
        )

        return jsonify({
            "error": "Unable to retrieve historical records."
        }), 500


# ==================================================
# REPORT CONFIGURATION
# ==================================================

SUPPORTED_FORMATS = {
    "csv",
    "pdf",
    "excel",
    "json"
}

SUPPORTED_SCOPES = {
    "latest",
    "history"
}


# ==================================================
# RETRIEVE REPORT DATA
# ==================================================

def get_report_data(scope, server=None):

    """
    Retrieve latest or historical monitoring records.

    latest:
        Reads the latest CSV report.

    history:
        Reads stored records from SQLite.
    """

    if scope not in SUPPORTED_SCOPES:

        raise ValueError(
            "Invalid report scope."
        )

    if scope == "latest":

        if not CSV_FILE.exists():

            raise FileNotFoundError(
                "Latest health report not found. "
                "Run main.py first."
            )

        df = pd.read_csv(CSV_FILE)

        if server is not None:

            if "Server" not in df.columns:

                raise ValueError(
                    "Server column is missing from the CSV report."
                )

            df = df[
                df["Server"].astype(str) == server
            ]

    else:

        if not DB_FILE.exists():

            raise FileNotFoundError(
                "Historical database not found."
            )

        query = """
            SELECT
                scan_time,
                server,
                cpu_usage,
                cpu_status,
                memory_usage,
                memory_status,
                disk_usage,
                disk_status,
                docker_status,
                nginx_status,
                uptime,
                overall_status,
                error
            FROM server_health
        """

        parameters = ()

        if server is not None:

            query += " WHERE server = ?"
            parameters = (server,)

        query += " ORDER BY scan_time ASC"

        with sqlite3.connect(DB_FILE) as connection:

            df = pd.read_sql_query(
                query,
                connection,
                params=parameters
            )

    if df.empty:

        raise ValueError(
            "No monitoring records are available for this report."
        )

    return df.fillna("")


# ==================================================
# GENERATE PDF REPORT
# ==================================================

def generate_pdf_report(df, title):

    """
    Generate a formatted PDF monitoring report.
    """

    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import (
        getSampleStyleSheet,
        ParagraphStyle
    )
    from reportlab.lib.units import mm

    from reportlab.platypus import (
        SimpleDocTemplate,
        Paragraph,
        Spacer,
        Table,
        TableStyle
    )

    buffer = BytesIO()

    document = SimpleDocTemplate(
        buffer,
        pagesize=landscape(A4),
        rightMargin=12 * mm,
        leftMargin=12 * mm,
        topMargin=15 * mm,
        bottomMargin=15 * mm
    )

    styles = getSampleStyleSheet()

    cell_style = ParagraphStyle(
        "ReportCell",
        parent=styles["BodyText"],
        fontSize=7,
        leading=9,
        wordWrap="CJK"
    )

    elements = []

    # Report title.

    elements.append(
        Paragraph(
            escape(title),
            styles["Title"]
        )
    )

    elements.append(
        Paragraph(
            "Generated: " + datetime.now().strftime(
                "%Y-%m-%d %H:%M:%S"
            ),
            styles["Normal"]
        )
    )

    elements.append(
        Spacer(1, 12)
    )

    # Monitoring summary.

    elements.append(
        Paragraph(
            "Monitoring Summary",
            styles["Heading2"]
        )
    )

    status_column = (
        "Overall Status"
        if "Overall Status" in df.columns
        else "overall_status"
    )

    if status_column in df.columns:

        status_counts = (
            df[status_column]
            .astype(str)
            .str.upper()
            .value_counts()
        )

        summary_data = [
            ["Metric", "Count"],
            ["Total Records", str(len(df))],
            ["Healthy", str(status_counts.get("HEALTHY", 0))],
            ["Warning", str(status_counts.get("WARNING", 0))],
            ["Critical", str(status_counts.get("CRITICAL", 0))],
            ["Failed", str(status_counts.get("FAILED", 0))]
        ]

    else:

        summary_data = [
            ["Metric", "Count"],
            ["Total Records", str(len(df))]
        ]

    summary_table = Table(
        summary_data,
        colWidths=[
            45 * mm,
            35 * mm
        ]
    )

    summary_table.setStyle(
        TableStyle([
            (
                "BACKGROUND",
                (0, 0),
                (-1, 0),
                colors.HexColor("#dbeafe")
            ),
            (
                "TEXTCOLOR",
                (0, 0),
                (-1, -1),
                colors.HexColor("#1e293b")
            ),
            (
                "GRID",
                (0, 0),
                (-1, -1),
                0.4,
                colors.HexColor("#cbd5e1")
            ),
            (
                "PADDING",
                (0, 0),
                (-1, -1),
                7
            )
        ])
    )

    elements.append(summary_table)

    elements.append(
        Spacer(1, 18)
    )

    # Monitoring records.

    elements.append(
        Paragraph(
            "Monitoring Records",
            styles["Heading2"]
        )
    )

    headers = [
        Paragraph(
            "<b>" + escape(str(column)) + "</b>",
            cell_style
        )
        for column in df.columns
    ]

    table_data = [headers]

    for row in df.itertuples(
        index=False,
        name=None
    ):

        table_data.append([
            Paragraph(
                escape(str(value)),
                cell_style
            )
            for value in row
        ])

    available_width = (
        landscape(A4)[0] - 24 * mm
    )

    column_width = (
        available_width / max(len(df.columns), 1)
    )

    report_table = Table(
        table_data,
        colWidths=[
            column_width
        ] * len(df.columns),
        repeatRows=1
    )

    report_table.setStyle(
        TableStyle([
            (
                "BACKGROUND",
                (0, 0),
                (-1, 0),
                colors.HexColor("#1e3a5f")
            ),
            (
                "TEXTCOLOR",
                (0, 0),
                (-1, 0),
                colors.white
            ),
            (
                "GRID",
                (0, 0),
                (-1, -1),
                0.4,
                colors.HexColor("#cbd5e1")
            ),
            (
                "VALIGN",
                (0, 0),
                (-1, -1),
                "TOP"
            ),
            (
                "ROWBACKGROUNDS",
                (0, 1),
                (-1, -1),
                [
                    colors.white,
                    colors.HexColor("#f1f5f9")
                ]
            ),
            (
                "PADDING",
                (0, 0),
                (-1, -1),
                5
            )
        ])
    )

    elements.append(report_table)

    document.build(elements)

    buffer.seek(0)

    return buffer


# ==================================================
# CREATE EXPORT FILE
# ==================================================

def create_export_file(
    df,
    file_format,
    title
):

    """
    Convert monitoring data into the selected format.
    """

    buffer = BytesIO()

    if file_format == "csv":

        content = df.to_csv(
            index=False
        )

        buffer.write(
            content.encode("utf-8")
        )

        mime_type = "text/csv"
        extension = "csv"

    elif file_format == "json":

        content = df.to_json(
            orient="records",
            force_ascii=False,
            indent=2
        )

        buffer.write(
            content.encode("utf-8")
        )

        mime_type = "application/json"
        extension = "json"

    elif file_format == "excel":

        df.to_excel(
            buffer,
            index=False,
            engine="openpyxl"
        )

        mime_type = (
            "application/vnd.openxmlformats-officedocument."
            "spreadsheetml.sheet"
        )

        extension = "xlsx"

    elif file_format == "pdf":

        buffer = generate_pdf_report(
            df,
            title
        )

        mime_type = "application/pdf"
        extension = "pdf"

    else:

        raise ValueError(
            "Unsupported file format."
        )

    buffer.seek(0)

    return (
        buffer,
        mime_type,
        extension
    )


# ==================================================
# INDIVIDUAL SERVER DOWNLOAD
# ==================================================

@app.route(
    "/download/server/<path:server>"
)
def download_server_report(server):

    server = unquote(server)

    file_format = request.args.get(
        "format",
        ""
    ).lower()

    scope = request.args.get(
        "scope",
        ""
    ).lower()

    if server not in get_registered_servers():

        return "Unregistered server.", 403

    if file_format not in SUPPORTED_FORMATS:

        return "Unsupported file format.", 400

    if scope not in SUPPORTED_SCOPES:

        return "Invalid report scope.", 400

    try:

        df = get_report_data(
            scope,
            server
        )

        title = (
            f"Server Monitoring Report - {server}"
        )

        buffer, mime_type, extension = create_export_file(
            df,
            file_format,
            title
        )

        filename = (
            f"server_{server}_{scope}_report.{extension}"
        )

        return send_file(
            buffer,
            mimetype=mime_type,
            as_attachment=True,
            download_name=filename
        )

    except FileNotFoundError as error:

        return str(error), 404

    except ValueError as error:

        return str(error), 400

    except Exception:

        app.logger.exception(
            "Server report export failed."
        )

        return (
            "Unable to generate server report.",
            500
        )


# ==================================================
# COMPLETE DASHBOARD DOWNLOAD
# ==================================================

@app.route("/download/all")
def download_dashboard_report():

    scope = request.args.get(
        "scope",
        ""
    ).lower()

    file_format = request.args.get(
        "format",
        ""
    ).lower()

    if file_format not in SUPPORTED_FORMATS:

        return "Unsupported file format.", 400

    if scope not in SUPPORTED_SCOPES:

        return "Invalid report scope.", 400

    try:

        df = get_report_data(scope)

        title = (
            "Complete Infrastructure Monitoring Report"
        )

        buffer, mime_type, extension = create_export_file(
            df,
            file_format,
            title
        )

        filename = (
            f"infrastructure_dashboard_{scope}_report."
            f"{extension}"
        )

        return send_file(
            buffer,
            mimetype=mime_type,
            as_attachment=True,
            download_name=filename
        )

    except FileNotFoundError as error:

        return str(error), 404

    except ValueError as error:

        return str(error), 400

    except Exception:

        app.logger.exception(
            "Dashboard report export failed."
        )

        return (
            "Unable to generate dashboard report.",
            500
        )


# ==================================================
# APPLICATION START
# ==================================================

if __name__ == "__main__":

    app.run(
        debug=False
    )
