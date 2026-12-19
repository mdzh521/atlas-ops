import os
import tempfile

from scripts.testdb import temporary_database

folder = tempfile.TemporaryDirectory()
os.environ.update(
    ATLAS_DATA=folder.name,
    ATLAS_LIVE="0",
    ATLAS_ALERT_URL="",
    ATLAS_ALERT_KEY="",
    ATLAS_ALLOW_CONNECTIONS="1",
    ATLAS_CREDENTIAL_KEY="",
    ATLAS_CLUSTERS="{}",
    ATLAS_ADMIN="test-123456789",
    PUBLIC_URL="http://testserver",
)

# An isolated PostgreSQL database per process, including the DOM test server.
os.environ["ATLAS_DATABASE_URL"] = temporary_database()
os.environ["ATLAS_TENANT"] = ""
