
from service_management.service_installer import install_service

SERVER_IP = "15.134.145.64"

result = install_service(
    server_ip=SERVER_IP,
    service_name="ssh",
    confirmed=False
)

print("\nSERVICE INSTALLER TEST")
print("=" * 45)

for key, value in result.items():
    print(f"{key}: {value}")
