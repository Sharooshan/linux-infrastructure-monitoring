
from service_management.service_controller import control_service

SERVER_IP = "15.134.145.64"

# SSH should already be running.
# This test checks the current status without changing the server.
result = control_service(
    server_ip=SERVER_IP,
    service_name="ssh",
    action="start",
    confirmed=False
)

print("\nSERVICE CONTROLLER TEST")
print("=" * 45)

for key, value in result.items():
    print(f"{key}: {value}")
