
import paramiko


def connect_server(hostname, username, key_file):

    ssh = paramiko.SSHClient()

    ssh.set_missing_host_key_policy(
        paramiko.AutoAddPolicy()
    )

    ssh.connect(
        hostname=hostname,
        username=username,
        key_filename=key_file,
        timeout=15,
        banner_timeout=15,
        auth_timeout=15
    )

    return ssh


def execute_command(ssh, command):

    stdin, stdout, stderr = ssh.exec_command(
        command,
        timeout=30
    )

    output = stdout.read().decode(
        "utf-8",
        errors="replace"
    ).strip()

    error = stderr.read().decode(
        "utf-8",
        errors="replace"
    ).strip()

    if not output and error:
        raise RuntimeError(error)

    return output
