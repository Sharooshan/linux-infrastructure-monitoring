
from monitor import execute_command


# ==================================================
# SUPPORTED LINUX SERVICES
# ==================================================

SERVICE_CATALOG = {
    "nginx": {
        "label": "Nginx",
        "units": ["nginx.service"]
    },
    "docker": {
        "label": "Docker",
        "units": ["docker.service"]
    },
    "apache": {
        "label": "Apache",
        "units": ["apache2.service", "httpd.service"]
    },
    "mysql": {
        "label": "MySQL",
        "units": ["mysql.service", "mariadb.service"]
    },
    "postgresql": {
        "label": "PostgreSQL",
        "units": ["postgresql.service"]
    },
    "ssh": {
        "label": "SSH",
        "units": ["ssh.service", "sshd.service"]
    },
    "cron": {
        "label": "Cron",
        "units": ["cron.service", "crond.service"]
    }
}


# ==================================================
# STAGE 1 - CHECK ONE SERVICE
# ==================================================

def check_service(ssh, service_id):

    if service_id not in SERVICE_CATALOG:
        raise ValueError("Unsupported service.")

    service = SERVICE_CATALOG[service_id]

    for unit in service["units"]:

        command = (
            "if command -v systemctl >/dev/null 2>&1; then "
            f"systemctl show {unit} --no-pager "
            "--property=LoadState --property=ActiveState; "
            "else echo SYSTEMCTL_UNAVAILABLE; fi"
        )

        try:
            output = execute_command(ssh, command)

        except Exception:
            return {
                "service": service_id,
                "name": service["label"],
                "installed": None,
                "status": "unknown",
                "message": "Unable to retrieve service information."
            }

        if "SYSTEMCTL_UNAVAILABLE" in output:
            return {
                "service": service_id,
                "name": service["label"],
                "installed": None,
                "status": "unknown",
                "message": "systemd is not available on this server."
            }

        properties = {}

        for line in output.splitlines():

            if "=" in line:
                key, value = line.split("=", 1)
                properties[key.strip()] = value.strip()

        load_state = properties.get(
            "LoadState", ""
        ).lower()

        active_state = properties.get(
            "ActiveState", ""
        ).lower()

        if load_state == "not-found":
            continue

        if load_state in ("loaded", "masked"):

            if load_state == "masked":
                status = "masked"

            elif active_state == "active":
                status = "running"

            elif active_state == "failed":
                status = "failed"

            elif active_state == "inactive":
                status = "stopped"

            else:
                status = "unknown"

            return {
                "service": service_id,
                "name": service["label"],
                "installed": True,
                "status": status,
                "unit": unit,
                "message": "Service information retrieved."
            }

        return {
            "service": service_id,
            "name": service["label"],
            "installed": None,
            "status": "unknown",
            "message": "Unable to determine service installation status."
        }

    return {
        "service": service_id,
        "name": service["label"],
        "installed": False,
        "status": "not_installed",
        "message": "Service is not installed."
    }


# ==================================================
# STAGE 1 - CHECK MULTIPLE SERVICES
# ==================================================

def check_services(ssh, selected_services):

    return [
        check_service(ssh, service_id)
        for service_id in selected_services
    ]


# ==================================================
# STAGE 2 - FIND INSTALLED SERVICE UNIT
# ==================================================

def get_service_unit(ssh, service_id):

    if service_id not in SERVICE_CATALOG:
        raise ValueError("Unsupported service.")

    service = SERVICE_CATALOG[service_id]

    for unit in service["units"]:

        command = (
            "systemctl show "
            f"{unit} "
            "--property=LoadState --value"
        )

        output = execute_command(ssh, command)

        load_state = output.strip().lower()

        if load_state == "loaded":
            return unit

        if load_state == "masked":
            raise ValueError(
                f"{service['label']} is masked and cannot be managed."
            )

    raise ValueError(
        f"{service['label']} is not installed."
    )


# ==================================================
# STAGE 2 - EXECUTE SERVICE ACTION
# ==================================================

def execute_service_action(ssh, unit, action):

    allowed_actions = {
        "start",
        "stop",
        "restart"
    }

    if action not in allowed_actions:
        raise ValueError("Unsupported service action.")

    # Unit names and actions come from fixed allowlists.
    command = (
        f"sudo -n systemctl {action} {unit}"
    )

    stdin, stdout, stderr = ssh.exec_command(
        command,
        timeout=30
    )

    exit_code = stdout.channel.recv_exit_status()

    output = stdout.read().decode(
        "utf-8",
        errors="replace"
    ).strip()

    error = stderr.read().decode(
        "utf-8",
        errors="replace"
    ).strip()

    if exit_code != 0:

        raise RuntimeError(
            error or f"Service {action} operation failed."
        )

    return output


# ==================================================
# STAGE 2 - VERIFY SERVICE STATUS
# ==================================================

def verify_service_action(ssh, service_id):

    return check_service(
        ssh,
        service_id
    )


# ==================================================
# STAGE 2 - MAIN SERVICE MANAGEMENT FUNCTION
# ==================================================

def manage_service(ssh, service_id, action):

    allowed_actions = {
        "start",
        "stop",
        "restart"
    }

    if action not in allowed_actions:
        raise ValueError("Unsupported service action.")

    if service_id not in SERVICE_CATALOG:
        raise ValueError("Unsupported service.")

    service = SERVICE_CATALOG[service_id]

    # Find the correct installed service unit.
    unit = get_service_unit(
        ssh,
        service_id
    )

    # Execute the requested operation.
    command_output = execute_service_action(
        ssh,
        unit,
        action
    )

    # Check the service status after the operation.
    verification = verify_service_action(
        ssh,
        service_id
    )

    return {
        "service": service_id,
        "name": service["label"],
        "unit": unit,
        "action": action,
        "success": True,
        "message": (
            f"{service['label']} {action} command completed."
        ),
        "status": verification["status"],
        "verification": verification,
        "output": command_output
    }
