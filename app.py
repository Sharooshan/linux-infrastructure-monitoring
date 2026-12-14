from flask import (
    Flask,
    render_template,
    jsonify,
    send_file,
    request
)

import pandas as pd
import sqlite3

from pathlib import Path
from urllib.parse import unquote
from io import BytesIO
from datetime import datetime
from xml.sax.saxutils import escape

from monitor import connect_server, execute_command


app = Flask(__name__)

BASE_DIR = Path(__file__).resolve().parent
REPORT_DIR = BASE_DIR / "reports"

CSV_FILE = REPORT_DIR / "health_report.csv"
DB_FILE = REPORT_DIR / "health_history.db"
SERVERS_FILE = BASE_DIR / "servers.txt"
KEY_FILE = BASE_DIR / "cloud.pem"


# ==================================================
# SERVER CONFIGURATION
# ==================================================

def get_registered_servers():

    if not SERVERS_FILE.exists():
        return set()

    with open(SERVERS_FILE, "r", encoding="utf-8") as file:

        return {
            line.strip()
            for line in file
            if line.strip() and not line.strip().startswith("#")
        }


# ==================================================
# DASHBOARD
# ==================================================

@app.route("/")
def dashboard():

    if not CSV_FILE.exists():
        return "Health report not found. Run python main.py first.", 404

    df = pd.read_csv(CSV_FILE).fillna("")

    required_columns = ["Server", "Overall Status"]

    for column in required_columns:
        if column not in df.columns:
            return f"Required report column missing: {column}", 500

    servers = df.to_dict(orient="records")

    total = len(df)

    healthy = int(
        (df["Overall Status"].astype(str).str.upper() == "HEALTHY").sum()
    )

    warning = int(
        (df["Overall Status"].astype(str).str.upper() == "WARNING").sum()
    )

    critical = int(
        (df["Overall Status"].astype(str).str.upper() == "CRITICAL").sum()
    )

    failed = int(
        (df["Overall Status"].astype(str).str.upper() == "FAILED").sum()
    )

    availability = healthy / total * 100 if total else 0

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
        return jsonify({"error": "Unregistered server"}), 403

    ssh = None

    try:

        ssh = connect_server(
            server,
            "ubuntu",
            str(KEY_FILE)
        )

        disk = execute_command(
            ssh,
            "du -x -h / --max-depth=1 2>/dev/null | sort -hr | head -10"
        )

        files = execute_command(
            ssh,
            "find / -xdev -type f -size +100M 2>/dev/null | head -20"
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

        app.logger.exception("Investigation failed")

        return jsonify({
            "error": "Unable to complete server investigation."
        }), 500

    finally:

        if ssh:
            ssh.close()


# ==================================================
# SERVER HISTORY API
# ==================================================

@app.route("/api/history/<path:server>")
def server_history(server):

    server = unquote(server)

    if server not in get_registered_servers():
        return jsonify({"error": "Unregistered server"}), 403

    if not DB_FILE.exists():
        return jsonify({"error": "Database not found"}), 404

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

        app.logger.exception("History retrieval failed")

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
        Reads all stored records from SQLite.
    """

    if scope not in SUPPORTED_SCOPES:
        raise ValueError("Invalid report scope.")

    if scope == "latest":

        if not CSV_FILE.exists():
            raise FileNotFoundError(
                "Latest health report not found. Run main.py first."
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
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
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

    # Report title

    elements.append(
        Paragraph(escape(title), styles["Title"])
    )

    elements.append(
        Paragraph(
            "Generated: " + datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            styles["Normal"]
        )
    )

    elements.append(Spacer(1, 12))

    # Monitoring summary

    elements.append(
        Paragraph("Monitoring Summary", styles["Heading2"])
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
        colWidths=[45 * mm, 35 * mm]
    )

    summary_table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#dbeafe")),
        ("TEXTCOLOR", (0, 0), (-1, -1), colors.HexColor("#1e293b")),
        ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#cbd5e1")),
        ("PADDING", (0, 0), (-1, -1), 7),
    ]))

    elements.append(summary_table)
    elements.append(Spacer(1, 18))

    # Monitoring records

    elements.append(
        Paragraph("Monitoring Records", styles["Heading2"])
    )

    headers = [
        Paragraph(
            "<b>" + escape(str(column)) + "</b>",
            cell_style
        )
        for column in df.columns
    ]

    table_data = [headers]

    for row in df.itertuples(index=False, name=None):

        table_data.append([
            Paragraph(
                escape(str(value)),
                cell_style
            )
            for value in row
        ])

    available_width = landscape(A4)[0] - 24 * mm

    column_width = available_width / max(len(df.columns), 1)

    report_table = Table(
        table_data,
        colWidths=[column_width] * len(df.columns),
        repeatRows=1
    )

    report_table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1e3a5f")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#cbd5e1")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [
            colors.white,
            colors.HexColor("#f1f5f9")
        ]),
        ("PADDING", (0, 0), (-1, -1), 5),
    ]))

    elements.append(report_table)

    document.build(elements)

    buffer.seek(0)

    return buffer


# ==================================================
# CREATE EXPORT FILE
# ==================================================

def create_export_file(df, file_format, title):

    """
    Convert monitoring data into the selected format.
    """

    buffer = BytesIO()

    if file_format == "csv":

        content = df.to_csv(index=False)

        buffer.write(content.encode("utf-8"))

        mime_type = "text/csv"
        extension = "csv"

    elif file_format == "json":

        content = df.to_json(
            orient="records",
            force_ascii=False,
            indent=2
        )

        buffer.write(content.encode("utf-8"))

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

        buffer = generate_pdf_report(df, title)

        mime_type = "application/pdf"
        extension = "pdf"

    else:

        raise ValueError("Unsupported file format.")

    buffer.seek(0)

    return buffer, mime_type, extension


# ==================================================
# INDIVIDUAL SERVER DOWNLOAD
# ==================================================

@app.route("/download/server/<path:server>")
def download_server_report(server):

    server = unquote(server)

    file_format = request.args.get("format", "").lower()
    scope = request.args.get("scope", "").lower()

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

        title = f"Server Monitoring Report - {server}"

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

        app.logger.exception("Server report export failed")

        return "Unable to generate server report.", 500


# ==================================================
# COMPLETE DASHBOARD DOWNLOAD
# ==================================================

@app.route("/download/all")
def download_dashboard_report():

    scope = request.args.get("scope", "").lower()
    file_format = request.args.get("format", "").lower()

    if file_format not in SUPPORTED_FORMATS:
        return "Unsupported file format.", 400

    if scope not in SUPPORTED_SCOPES:
        return "Invalid report scope.", 400

    try:

        df = get_report_data(scope)

        title = "Complete Infrastructure Monitoring Report"

        buffer, mime_type, extension = create_export_file(
            df,
            file_format,
            title
        )

        filename = (
            f"infrastructure_dashboard_{scope}_report.{extension}"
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

        app.logger.exception("Dashboard report export failed")

        return "Unable to generate dashboard report.", 500


# ==================================================
# APPLICATION START
# ==================================================

if __name__ == "__main__":

    app.run(
        debug=False
    )
