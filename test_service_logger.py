
from pprint import pprint

from service_management.service_logger import (
    initialize_service_logger,
    log_service_action,
    get_service_history
)

# Initialise the database
initialize_service_logger()

# Insert a sample service operation
record_id = log_service_action(
    server_ip="15.134.145.64",
    service_name="ssh",
    action="start",
    previous_status="RUNNING",
    final_status="RUNNING",
    success=True,
    message="Service is already running. No change was needed."
)

print("\nSERVICE LOGGER TEST")
print("=" * 50)
print("Record ID:", record_id)

# Retrieve saved history
history = get_service_history()

print("\nSAVED SERVICE HISTORY")
print("=" * 50)

pprint(history)
