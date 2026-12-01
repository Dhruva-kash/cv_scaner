"""Start the Local ATS application.

    python run.py

Reads .env, creates the database if needed, and serves the API and UI on the
configured host and port.
"""
from backend.main import run

if __name__ == "__main__":
    run()
