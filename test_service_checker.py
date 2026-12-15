
from pprint import pprint

from service_management.service_checker import (
    check_multiple_services
)

SERVER_IP = "15.134.145.64"

SERVICES = [
    "nginx",
    "docker",
    "apache",
    "mysql",
    "postgresql",
    "ssh",
    "cron"
]

results = check_multiple_services(
    server_ip=SERVER_IP,
    service_names=SERVICES
)

print("\nLINUX SERVICE CHECK RESULTS")
print("=" * 45)

print(f"Server: {results['server']}")
print(f"Services checked: {results['total_checked']}")

for item in results["results"]:
    print("\nService:", item["service"].upper())
    print("Status:", item["status"])
    print("Message:", item["message"])
