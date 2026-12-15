
"""
Linux Service Installer
Stage 2 - Module 2

Installs approved Ubuntu services on registered Linux servers.
Uses a fixed package allowlist. Does not accept arbitrary shell commands.
"""

import ipaddress
import re
import shlex
import subprocess
from pathlib import Path

from service_management.service_checker import check_service

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_KEY_PATH = PROJECT_ROOT / "cloud.pem"
SERVER_FILE = PROJECT_ROOT / "servers.txt"

SSH_USERNAME = "ubuntu"
SSH_TIMEOUT = 15
INSTALL_TIMEOUT = 900

# Only these services and packages can be installed.
SERVICE_PACKAGES = {
    "nginx": "nginx",
    "docker": "docker.io",
    "apache": "apache2",
    "mysql": "mysql-server",
    "postgresql": "postgresql",
    "ssh": "openssh-server",
    "cron": "cron",
}


def validate_server_ip(server_ip):
    try:
        return str(ipaddress.ip_address(server_ip.strip()))
    except (ValueError, AttributeError):
        raise ValueError("Invalid server IP address.")


def get_registered_servers():
    """
    Reads IPv4 addresses from servers.txt.
    Each line must contain the IP address of a registered server.
    Other text on the same line is allowed.
    """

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


def install_service(
    server_ip,
    service_name,
    confirmed=False,
    key_path=None
):
    """
    Installs an approved service if it is not already installed.

    confirmed must be True before an installation can begin.
    """

    try:
        server_ip = validate_server_ip(server_ip)
        service_name = service_name.lower().strip()

        if service_name not in SERVICE_PACKAGES:
            raise ValueError("Unsupported service.")

        # Only allow servers listed in servers.txt.
        registered_servers = get_registered_servers()

        if server_ip not in registered_servers:
            raise PermissionError(
                "This server is not registered in servers.txt."
            )

        # Check the current service status first.
        current_status = check_service(
            server_ip,
            service_name,
            key_path
        )

        if current_status["status"] in ("RUNNING", "STOPPED"):
            return {
                "success": True,
                "service": service_name,
                "server": server_ip,
                "status": "ALREADY INSTALLED",
                "message": "The service is already installed. No installation was performed."
            }

        if current_status["status"] != "NOT INSTALLED":
            return {
                "success": False,
                "service": service_name,
                "server": server_ip,
                "status": "CHECK FAILED",
                "message": current_status.get(
                    "message",
                    "Could not verify the current service status."
                )
            }

        # Require explicit confirmation before changing the server.
        if confirmed is not True:
            return {
                "success": False,
                "service": service_name,
                "server": server_ip,
                "status": "CONFIRMATION REQUIRED",
                "message": "Installation has not started. Explicit confirmation is required."
            }

        if key_path is None:
            key_path = DEFAULT_KEY_PATH

        key_path = Path(key_path).resolve()

        if not key_path.is_file():
            raise FileNotFoundError(
                f"SSH private key not found: {key_path}"
            )

        package_name = SERVICE_PACKAGES[service_name]

        # Package name comes only from the fixed allowlist above.
        safe_package = shlex.quote(package_name)

        remote_command = (
            "sudo -n apt-get "
            "-o DPkg::Lock::Timeout=120 update "
            "&& sudo -n apt-get "
            "-o DPkg::Lock::Timeout=120 "
            "install -y --no-install-recommends "
            f"-- {safe_package}"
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
            timeout=INSTALL_TIMEOUT,
            check=False
        )

        output = (result.stdout or "").strip()
        error_output = (result.stderr or "").strip()

        if result.returncode != 0:
            return {
                "success": False,
                "service": service_name,
                "server": server_ip,
                "status": "INSTALLATION FAILED",
                "message": (
                    error_output[-4000:]
                    or output[-4000:]
                    or "The installation command failed."
                )
            }

        # Verify the service after installation.
        final_status = check_service(
            server_ip,
            service_name,
            key_path
        )

        return {
            "success": final_status["status"] in ("RUNNING", "STOPPED"),
            "service": service_name,
            "server": server_ip,
            "status": final_status["status"],
            "message": (
                "Installation completed. "
                + final_status.get("message", "")
            ),
            "installation_output": output[-4000:]
        }

    except subprocess.TimeoutExpired:
        return {
            "success": False,
            "service": service_name,
            "server": server_ip,
            "status": "TIMEOUT",
            "message": "Installation timed out. Check the server before retrying."
        }

    except Exception as error:
        return {
            "success": False,
            "service": service_name,
            "server": server_ip,
            "status": "ERROR",
            "message": str(error)
        }
