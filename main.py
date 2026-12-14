
import re
import pandas as pd

from pathlib import Path
from datetime import datetime

from logger import logger

from monitor import (
    connect_server,
    execute_command
)

from database import (
    init_db,
    save_scan
)


# ==========================================
# PROJECT CONFIGURATION
# ==========================================

BASE_DIR = Path(__file__).resolve().parent

REPORT_DIR = BASE_DIR / "reports"
SERVERS_FILE = BASE_DIR / "servers.txt"
KEY_FILE = BASE_DIR / "cloud.pem"
CSV_FILE = REPORT_DIR / "health_report.csv"

USERNAME = "ubuntu"


# ==========================================
# INITIALISE DATABASE AND DIRECTORIES
# ==========================================

REPORT_DIR.mkdir(
    parents=True,
    exist_ok=True
)

init_db()


# ==========================================
# STATUS CALCULATION
# ==========================================

def get_status(value):

    if value > 90:
        return "CRITICAL"

    elif value > 80:
        return "WARNING"

    return "HEALTHY"


# ==========================================
# CPU USAGE
# ==========================================

def get_cpu_usage(cpu_output):

    match = re.search(
        r'([\d.]+)\s*id\b',
        cpu_output,
        re.IGNORECASE
    )

    if not match:
        raise ValueError(
            f"Could not parse CPU output: {cpu_output}"
        )

    idle = float(match.group(1))

    return round(
        max(0, min(100, 100 - idle))
    )


# ==========================================
# MEMORY USAGE
# ==========================================

def get_memory_usage(output):

    for line in output.splitlines():

        parts = line.split()

        if parts and parts[0] == "Mem:":

            total = int(parts[1])

            if total <= 0:
                raise ValueError("Invalid total memory")

            # Use available memory when supported.
            if len(parts) >= 7:

                available = int(parts[6])
                used = total - available

            else:

                used = int(parts[2])

            percentage = (used / total) * 100

            return round(
                max(0, min(100, percentage))
            )

    raise ValueError(
        "Could not parse memory usage"
    )


# ==========================================
# DISK USAGE
# ==========================================

def get_disk_usage(output):

    for line in output.splitlines():

        parts = line.split()

        # df -P / normally returns the mount point
        # as the final column.
        if parts and parts[-1] == "/":

            match = re.search(
                r'(\d+)%',
                line
            )

            if match:
                return int(match.group(1))

    raise ValueError(
        "Could not parse disk usage"
    )


# ==========================================
# FAILED SERVER RECORD
# ==========================================

def create_failed_record(server, error):

    return {

        "Server": server,

        "CPU %": 0,
        "CPU Status": "FAILED",

        "Memory %": 0,
        "Memory Status": "FAILED",

        "Disk %": 0,
        "Disk Status": "FAILED",

        "Docker": "UNKNOWN",
        "Nginx": "UNKNOWN",

        "Uptime": "UNKNOWN",

        "Last Scan": datetime.now().astimezone().isoformat(
            timespec="seconds"
        ),

        "Overall Status": "FAILED",

        "Error": str(error)

    }


# ==========================================
# SERVER MONITORING
# ==========================================

def monitor_server(server):

    ssh = None

    try:

        logger.info(
            f"Connecting to server: {server}"
        )

        ssh = connect_server(
            server,
            USERNAME,
            str(KEY_FILE)
        )

        # Collect CPU information
        cpu_output = execute_command(
            ssh,
            "top -bn1 | grep -E 'Cpu\\(s\\)|%Cpu'"
        )

        # Collect disk information
        disk_output = execute_command(
            ssh,
            "df -P /"
        )

        # Collect memory information
        memory_output = execute_command(
            ssh,
            "free -m"
        )

        # Collect uptime
        uptime = execute_command(
            ssh,
            "uptime -p"
        )

        # Check services
        docker = execute_command(
            ssh,
            "systemctl is-active docker"
        )

        nginx = execute_command(
            ssh,
            "systemctl is-active nginx"
        )

        # Calculate resource usage
        cpu_usage = get_cpu_usage(cpu_output)

        memory_usage = get_memory_usage(
            memory_output
        )

        disk_usage = get_disk_usage(
            disk_output
        )

        # Individual statuses
        cpu_status = get_status(cpu_usage)

        memory_status = get_status(
            memory_usage
        )

        disk_status = get_status(
            disk_usage
        )

        # Overall health status
        statuses = [
            cpu_status,
            memory_status,
            disk_status
        ]

        if "CRITICAL" in statuses:

            overall = "CRITICAL"

        elif "WARNING" in statuses:

            overall = "WARNING"

        else:

            overall = "HEALTHY"

        scan_time = datetime.now().astimezone().isoformat(
            timespec="seconds"
        )

        # Log monitoring results
        logger.info(
            f"{server} | "
            f"CPU: {cpu_usage}% | "
            f"Memory: {memory_usage}% | "
            f"Disk: {disk_usage}% | "
            f"Status: {overall}"
        )

        return {

            "Server": server,

            "CPU %": cpu_usage,
            "CPU Status": cpu_status,

            "Memory %": memory_usage,
            "Memory Status": memory_status,

            "Disk %": disk_usage,
            "Disk Status": disk_status,

            "Docker": docker,
            "Nginx": nginx,

            "Uptime": uptime,

            "Last Scan": scan_time,

            "Overall Status": overall,

            "Error": "None"

        }

    except Exception as error:

        logger.error(
            f"{server} failed: {error}"
        )

        return create_failed_record(
            server,
            error
        )

    finally:

        if ssh is not None:

            ssh.close()


# ==========================================
# MAIN EXECUTION
# ==========================================

def main():

    logger.info(
        "Starting infrastructure health monitoring"
    )

    # Read configured servers
    with open(
        SERVERS_FILE,
        "r",
        encoding="utf-8"
    ) as file:

        servers = [
            line.strip()
            for line in file
            if line.strip()
            and not line.strip().startswith("#")
        ]

    if not servers:

        logger.warning(
            "No servers configured in servers.txt"
        )

        print("No servers configured.")

        return

    report = []

    # Monitor each server
    for server in servers:

        logger.info(
            f"Starting health check: {server}"
        )

        result = monitor_server(server)

        report.append(result)

    # ======================================
    # SAVE RESULTS TO SQLITE
    # ======================================

    save_scan(report)

    # ======================================
    # GENERATE CSV REPORT
    # ======================================

    df = pd.DataFrame(report)

    df.to_csv(
        CSV_FILE,
        index=False
    )

    # ======================================
    # SUMMARY
    # ======================================

    healthy = sum(
        1 for item in report
        if item["Overall Status"] == "HEALTHY"
    )

    warning = sum(
        1 for item in report
        if item["Overall Status"] == "WARNING"
    )

    critical = sum(
        1 for item in report
        if item["Overall Status"] == "CRITICAL"
    )

    failed = sum(
        1 for item in report
        if item["Overall Status"] == "FAILED"
    )

    print("\n===================================")
    print(" INFRASTRUCTURE HEALTH REPORT")
    print("===================================")

    print(f"Total Servers : {len(report)}")
    print(f"Healthy       : {healthy}")
    print(f"Warning       : {warning}")
    print(f"Critical      : {critical}")
    print(f"Failed        : {failed}")

    print("-----------------------------------")

    print("CSV report updated successfully.")
    print("SQLite history updated successfully.")

    print(f"CSV: {CSV_FILE}")

    print(
        f"Database: {REPORT_DIR / 'health_history.db'}"
    )

    print("===================================")

    logger.info(
        "Infrastructure health monitoring completed"
    )


# ==========================================
# APPLICATION ENTRY POINT
# ==========================================

if __name__ == "__main__":

    main()
