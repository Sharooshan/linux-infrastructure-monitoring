
"""
Linux Service Controller
Stage 2 - Module 3

Starts, stops and restarts approved Linux services.
Uses fixed service names and registered server validation.
"""

import ipaddress
import re
import subprocess
from pathlib import Path

from service_management.service_checker import (
    check_service,
    SUPPORTED_SERVICES
)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_KEY_PATH = PROJECT_ROOT / "cloud.pem"
SERVER_FILE = PROJECT_ROOT / "servers.txt"

SSH_USERNAME = "ubuntu"
SSH_TIMEOUT = 15
ACTION_TIMEOUT = 60

# SSH stop/restart is deliberately blocked to avoid losing
# remote access to the server.
BLOCKED_ACTIONS = {
    "ssh": ["stop", "restart"]
}


def validate_server_ip(server_ip):
    try:
        return str(ipaddress.ip_address(server_ip.strip()))
    except (ValueError, AttributeError):
        raise ValueError("Invalid server IP address.")


def get_registered_servers():
    if not SERVER_FILE.is_file():
        raise FileNotFoundError("servers.txt was not found.")

    registered_servers = set()

    with open(SERVER_FILE, "r", encoding="utf-8") as file:
        for line in file:
            line = line.strip()

            if not line or line.startswith("#"):
                continue

            possible_ips = re.findall(
                r"(?<![\w.])(?:\d{1,3}\.){3}\d{1,3}(?![\w.])",
                line
            )

            for possible_ip in possible_ips:
                try:
                    registered_servers.add(
                        str(ipaddress.ip_address(possible_ip))
                    )
                except ValueError:
                    continue

    return registered_servers


def control_service(
    server_ip,
    service_name,
    action,
    confirmed=False,
    key_path=None
):
    """
    Controls an installed service.

    Supported actions: start, stop, restart.
    Requires confirmed=True before executing a change.
    """

    try:
        server_ip = validate_server_ip(server_ip)
        service_name = service_name.lower().strip()
        action = action.lower().strip()

        if service_name not in SUPPORTED_SERVICES:
            raise ValueError("Unsupported service.")

        if action not in ("start", "stop", "restart"):
            raise ValueError("Unsupported action.")

        # Validate registered server.
        if server_ip not in get_registered_servers():
            raise PermissionError(
                "This server is not registered in servers.txt."
            )

        # Prevent accidentally disconnecting remote SSH access.
        if action in BLOCKED_ACTIONS.get(service_name, []):
            return {
                "success": False,
                "server": server_ip,
                "service": service_name,
                "action": action,
                "status": "ACTION BLOCKED",
                "message": (
                    "Stopping or restarting SSH through this remote "
                    "controller is disabled to protect server access."
                )
            }

        if key_path is None:
            key_path = DEFAULT_KEY_PATH

        key_path = Path(key_path).resolve()

        if not key_path.is_file():
            raise FileNotFoundError(
                f"SSH private key not found: {key_path}"
            )

        # Check current service status.
        current_status = check_service(
            server_ip,
            service_name,
            key_path
        )

        if current_status["status"] == "NOT INSTALLED":
            return {
                "success": False,
                "server": server_ip,
                "service": service_name,
                "action": action,
                "status": "NOT INSTALLED",
                "message": (
                    "This service is not installed. "
                    "Install it before trying to control it."
                )
            }

        if current_status["status"] == "ERROR":
            return {
                "success": False,
                "server": server_ip,
                "service": service_name,
                "action": action,
                "status": "CHECK FAILED",
                "message": current_status.get("message", "Status check failed.")
            }

        # Avoid unnecessary operations.
        if action == "start" and current_status["status"] == "RUNNING":
            return {
                "success": True,
                "server": server_ip,
                "service": service_name,
                "action": action,
                "status": "ALREADY RUNNING",
                "message": "The service is already running."
            }

        if action == "stop" and current_status["status"] == "STOPPED":
            return {
                "success": True,
                "server": server_ip,
                "service": service_name,
                "action": action,
                "status": "ALREADY STOPPED",
                "message": "The service is already stopped."
            }

        # Require explicit confirmation before changing the server.
        if confirmed is not True:
            return {
                "success": False,
                "server": server_ip,
                "service": service_name,
                "action": action,
                "status": "CONFIRMATION REQUIRED",
                "message": "No change was made. Explicit confirmation is required."
            }

        service_unit = SUPPORTED_SERVICES[service_name]

        # Both values come from fixed allowlists.
        remote_command = (
            f"sudo -n systemctl {action} {service_unit}"
        )

        ssh_command = [
            "ssh",
            "-i", str(key_path),
            "-o", "BatchMode=yes",
            "-o", f"ConnectTimeout={SSH_TIMEOUT}",
            "-o", "StrictHostKeyChecking=yes",
            "-o", "ServerAliveInterval=30",
            "-o", "ServerAliveCountMax=3",
            f"{SSH_USERNAME}@{server_ip}",
            remote_command
        ]

        result = subprocess.run(
            ssh_command,
            capture_output=True,
            text=True,
            timeout=ACTION_TIMEOUT,
            check=False
        )

        if result.returncode != 0:
            error_message = (
                result.stderr.strip()
                or result.stdout.strip()
                or "The service control command failed."
            )

            return {
                "success": False,
                "server": server_ip,
                "service": service_name,
                "action": action,
                "status": "OPERATION FAILED",
                "message": error_message[-4000:]
            }

        # Verify the service status after the operation.
        final_status = check_service(
            server_ip,
            service_name,
            key_path
        )

        expected_status = (
            "STOPPED" if action == "stop" else "RUNNING"
        )

        operation_success = (
            final_status["status"] == expected_status
        )

        return {
            "success": operation_success,
            "server": server_ip,
            "service": service_name,
            "action": action,
            "status": (
                "SUCCESS" if operation_success
                else "VERIFICATION FAILED"
            ),
            "service_status": final_status["status"],
            "message": (
                f"Service {action} command completed. "
                f"Final service status: {final_status['status']}."
            )
        }

    except subprocess.TimeoutExpired:
        return {
            "success": False,
            "server": server_ip,
            "service": service_name,
            "action": action,
            "status": "TIMEOUT",
            "message": "The operation timed out. Check the service status before retrying."
        }

    except Exception as error:
        return {
            "success": False,
            "server": server_ip,
            "service": service_name,
            "action": action,
            "status": "ERROR",
            "message": str(error)
        }
