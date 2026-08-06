"""
One-time setup script: creates the Databricks secret scope and stores the
Lakebase connection URL for databricks-bootcamp-assignment.
Run this locally (with the Databricks CLI configured) or from a notebook.
Never commit the resulting secret value anywhere.

Usage:
    python setup_secrets.py
"""
from databricks.sdk import WorkspaceClient
from databricks.sdk.service import workspace
import getpass

w = WorkspaceClient()

# Scope específico para databricks-bootcamp-assignment
SCOPE_NAME = "databricks-bootcamp-assignment"

# Create the scope for this specific Lakebase connection
w.secrets.create_scope(scope=SCOPE_NAME)

# Store the Lakebase URL
w.secrets.put_secret(
    scope=SCOPE_NAME,
    key="lakebase-url",
    string_value=getpass.getpass("Paste your Lakebase URL for databricks-bootcamp-assignment: ")
)

# Grant read permission to all users
w.secrets.put_acl(
    scope=SCOPE_NAME,
    principal="users",
    permission=workspace.AclPermission.READ,
)

print(f"✓ Secret scope '{SCOPE_NAME}' created successfully")
print("✓ Lakebase URL stored securely")
