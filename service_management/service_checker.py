
"""
Linux Service Checker
Stage 2 - Module 1

Checks whether supported Linux services are installed and running.
This module is strictly read-only.
"""

import ipaddress
import subprocess
from pathlib import Path


# Project configuration
PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_KEY_PATH = PROJECT_ROOT / "cloud.pem"

SSH_USERNAME = "ubuntu"
SSH_TIMEOUT = 15


# Only allow supported services.
# The values are fixed systemd service unit names.
SUPPORTED_SERVICES = {
    "nginx": "nginx.service",
    "docker": "docker.service",
    "apache": "apache2.service",
    "mysql": "mysql.service",
    "postgresql": "postgresql.service",
    "ssh": "ssh.service",
    "cron": "cron.service",
}


def validate_server_ip(server_ip):
    """Validate the server IP address."""

    try:
        return str(ipaddress.ip_address(server_ip))
    except ValueError:
        raise ValueError("Invalid server IP address.")


def check_service(server_ip, service_name, key_path=None):
    """
    Check a service on a remote Linux server.

    Returns:
        Dictionary containing service name, status and message.

    Possible statuses:
        RUNNING
        STOPPED
        NOT INSTALLED
        ERROR
    """

    try:
        server_ip = validate_server_ip(server_ip)

        service_name = service_name.lower().strip()

        if service_name not in SUPPORTED_SERVICES:
            raise ValueError("Unsupported service.")

        service_unit = SUPPORTED_SERVICES[service_name]

        if key_path is None:
            key_path = DEFAULT_KEY_PATH

        key_path = Path(key_path).resolve()

        if not key_path.is_file():
            raise FileNotFoundError(
                f"SSH private key not found: {key_path}"
            )

        # Fixed command: no user-supplied shell commands.
        remote_command = (
            f"systemctl show {service_unit} "
            "--property=LoadState "
            "--property=ActiveState "
            "--property=SubState "
            "--no-pager"
        )

        ssh_command = [
            "ssh",
            "-i", str(key_path),
            "-o", "BatchMode=yes",
            "-o", f"ConnectTimeout={SSH_TIMEOUT}",
            "-o", "StrictHostKeyChecking=yes",
            f"{SSH_USERNAME}@{server_ip}",
            remote_command
        ]

        result = subprocess.run(
            ssh_command,
            capture_output=True,
            text=True,
            timeout=SSH_TIMEOUT + 5,
            check=False
        )

        if result.returncode != 0:
            error_message = (
                result.stderr.strip()
                or "SSH connection or remote command failed."
            )

            return {
                "service": service_name,
                "unit": service_unit,
                "status": "ERROR",
                "message": error_message
            }

        # Convert systemctl output into a dictionary.
        properties = {}

        for line in result.stdout.splitlines():
            if "=" in line:
                key, value = line.split("=", 1)
                properties[key.strip()] = value.strip()

        load_state = properties.get("LoadState", "")
        active_state = properties.get("ActiveState", "")
        sub_state = properties.get("SubState", "")

        if load_state == "not-found" or not load_state:
            status = "NOT INSTALLED"
            message = "The service was not found on this server."

        elif load_state != "loaded":
            status = "ERROR"
            message = f"Unexpected service load state: {load_state}"

        elif active_state == "active":
            status = "RUNNING"
            message = "Installed and currently running."

        else:
            status = "STOPPED"
            message = (
                f"Installed but not running. "
                f"Current state: {active_state or 'unknown'}"
            )

        return {
            "service": service_name,
            "unit": service_unit,
            "status": status,
            "active_state": active_state,
            "sub_state": sub_state,
            "message": message
        }

    except subprocess.TimeoutExpired:
        return {
            "service": service_name,
            "status": "ERROR",
            "message": "SSH operation timed out."
        }

    except (ValueError, FileNotFoundError) as error:
        return {
            "service": service_name,
            "status": "ERROR",
            "message": str(error)
        }

    except Exception as error:
        return {
            "service": service_name,
            "status": "ERROR",
            "message": str(error)
        }


def check_multiple_services(server_ip, service_names, key_path=None):
    """Check multiple supported services on one server."""

    results = []

    for service_name in service_names:
        result = check_service(
            server_ip=server_ip,
            service_name=service_name,
            key_path=key_path
        )

        results.append(result)

    return {
        "server": server_ip,
        "total_checked": len(results),
        "results": results
    }
