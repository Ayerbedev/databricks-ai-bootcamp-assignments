"""
Databricks App boilerplate:
- Serves a small Flask API
- Reads/writes to Lakebase (Databricks-managed Postgres) via lakebase.py
- Manages tickets and ticket messages for databricks-bootcamp-assignment

Run locally:
    python app.py
Deploy as a Databricks App using app.yaml.
"""

import logging
import os
from datetime import datetime

from databricks.sdk import WorkspaceClient
from flask import Flask, jsonify, request, render_template

import lakebase

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("tickets-app")

app = Flask(__name__)
_w = WorkspaceClient()

TICKETS_TABLE = "tickets"
MESSAGES_TABLE = "ticket_messages"


def ensure_tables():
    """Create the tickets and ticket_messages tables in Lakebase if they don't exist yet."""
    lakebase.run_write(
        f"""
        CREATE TABLE IF NOT EXISTS {TICKETS_TABLE} (
            ticket_id TEXT PRIMARY KEY,
            title TEXT,
            status TEXT,
            created_by TEXT,
            created_at TIMESTAMP
        )
        """
    )
    
    lakebase.run_write(
        f"""
        CREATE TABLE IF NOT EXISTS {MESSAGES_TABLE} (
            message_id SERIAL PRIMARY KEY,
            ticket_id TEXT NOT NULL REFERENCES {TICKETS_TABLE}(ticket_id) ON DELETE CASCADE,
            message_text TEXT,
            author TEXT,
            created_at TIMESTAMP
        )
        """
    )


def _current_user_email() -> str:
    """
    Resolve the current user's email for ticket authorship tracking.

    Databricks Apps inject the logged-in user's identity via the
    X-Forwarded-Email header on every request. Fall back to the Databricks
    SDK's current_user API for local development where that header isn't set.
    """
    header_email = request.headers.get("X-Forwarded-Email")
    if header_email:
        return header_email
    return _w.current_user.me().user_name


@app.route("/healthz")
def healthz():
    return jsonify({"status": "ok"})


@app.route("/migrate-add-foreign-key", methods=["POST"])
def migrate_add_foreign_key():
    """Migration: Drop and recreate ticket_messages table with foreign key constraint.
    
    WARNING: This will DELETE ALL MESSAGES. Only run this once to migrate the schema.
    """
    try:
        # Drop the old table
        lakebase.run_write(f"DROP TABLE IF EXISTS {MESSAGES_TABLE} CASCADE")
        logger.info(f"Dropped {MESSAGES_TABLE} table")
        
        # Recreate with proper schema (including FK constraint)
        ensure_tables()
        logger.info(f"Recreated {MESSAGES_TABLE} with foreign key constraint")
        
        return jsonify({
            "message": "Migration complete: ticket_messages now has foreign key to tickets",
            "warning": "All previous messages were deleted"
        })
    except Exception as e:
        logger.exception("Migration failed")
        return jsonify({"error": str(e)}), 500


@app.route("/reset-messages-table", methods=["POST"])
def reset_messages_table():
    """Drop and recreate messages table with SERIAL (auto-increment)."""
    try:
        # Get current max message_id to preserve sequence
        max_id_result = lakebase.run_query(f"SELECT COALESCE(MAX(message_id), 0) as max_id FROM {MESSAGES_TABLE}")
        max_id = max_id_result[0]["max_id"] if max_id_result else 0
        
        # Drop and recreate
        lakebase.run_write(f"DROP TABLE IF EXISTS {MESSAGES_TABLE}")
        ensure_tables()
        
        # Set the sequence to continue from current max
        if max_id > 0:
            lakebase.run_write(f"ALTER SEQUENCE {MESSAGES_TABLE}_message_id_seq RESTART WITH {max_id + 1}")
        
        return jsonify({
            "message": "Messages table recreated with auto-increment",
            "next_id": max_id + 1
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.errorhandler(Exception)
def handle_exception(err):
    """Ensure all unhandled errors return JSON (not an HTML error page),
    so the frontend's resp.json() call never chokes on HTML."""
    logger.exception("Unhandled exception while processing request")
    status_code = getattr(err, "code", 500)
    if not isinstance(status_code, int):
        status_code = 500
    return jsonify({"error": str(err)}), status_code


@app.route("/")
def index():
    """Render the tickets management UI."""
    return render_template("index.html")


@app.route("/tickets", methods=["GET"])
def get_tickets():
    """Get all tickets."""
    ensure_tables()
    limit = int(request.args.get("limit", 100))
    rows = lakebase.run_query(
        f"SELECT ticket_id, title, status, created_by, created_at FROM {TICKETS_TABLE} ORDER BY created_at DESC LIMIT %s",
        (limit,),
    )
    return jsonify(rows)


@app.route("/tickets", methods=["POST"])
def create_ticket():
    """Create a new ticket."""
    ensure_tables()
    
    if not request.is_json:
        return jsonify({"error": "Content-Type must be application/json"}), 400
    
    data = request.json
    ticket_id = data.get("ticket_id")
    title = data.get("title")
    status = data.get("status", "open")
    created_by = data.get("created_by", _current_user_email())
    created_at = datetime.now()
    
    if not ticket_id or not title:
        return jsonify({"error": "ticket_id and title are required"}), 400
    
    lakebase.run_write(
        f"""
        INSERT INTO {TICKETS_TABLE} (ticket_id, title, status, created_by, created_at)
        VALUES (%s, %s, %s, %s, %s)
        """,
        (ticket_id, title, status, created_by, created_at),
    )
    
    return jsonify({
        "ticket_id": ticket_id,
        "title": title,
        "status": status,
        "created_by": created_by,
        "created_at": created_at.isoformat()
    }), 201


@app.route("/tickets/<ticket_id>", methods=["GET"])
def get_ticket(ticket_id):
    """Get a specific ticket."""
    ensure_tables()
    rows = lakebase.run_query(
        f"SELECT ticket_id, title, status, created_by, created_at FROM {TICKETS_TABLE} WHERE ticket_id = %s",
        (ticket_id,),
    )
    
    if not rows:
        return jsonify({"error": "Ticket not found"}), 404
    
    return jsonify(rows[0])


@app.route("/tickets/<ticket_id>/status", methods=["PATCH"])
def update_ticket_status(ticket_id):
    """Update a ticket's status."""
    ensure_tables()
    
    if not request.is_json:
        return jsonify({"error": "Content-Type must be application/json"}), 400
    
    data = request.json
    new_status = data.get("status")
    
    if not new_status:
        return jsonify({"error": "status is required"}), 400
    
    # Check if ticket exists
    rows = lakebase.run_query(
        f"SELECT ticket_id FROM {TICKETS_TABLE} WHERE ticket_id = %s",
        (ticket_id,),
    )
    
    if not rows:
        return jsonify({"error": "Ticket not found"}), 404
    
    # Update the status
    lakebase.run_write(
        f"UPDATE {TICKETS_TABLE} SET status = %s WHERE ticket_id = %s",
        (new_status, ticket_id),
    )
    
    return jsonify({
        "ticket_id": ticket_id,
        "status": new_status,
        "message": "Status updated successfully"
    })


@app.route("/tickets/<ticket_id>/messages", methods=["GET"])
def get_ticket_messages(ticket_id):
    """Get all messages for a specific ticket."""
    ensure_tables()
    rows = lakebase.run_query(
        f"SELECT message_id, ticket_id, message_text, author, created_at FROM {MESSAGES_TABLE} "
        f"WHERE ticket_id = %s ORDER BY created_at ASC",
        (ticket_id,),
    )
    return jsonify(rows)


@app.route("/tickets/<ticket_id>/messages", methods=["POST"])
def create_ticket_message(ticket_id):
    """Create a new message for a ticket with auto-increment message_id."""
    ensure_tables()
    
    if not request.is_json:
        return jsonify({"error": "Content-Type must be application/json"}), 400
    
    data = request.json
    message_text = data.get("message_text")
    author = data.get("author", _current_user_email())
    created_at = datetime.now()
    
    if not message_text:
        return jsonify({"error": "message_text is required"}), 400
    
    # Check if ticket exists (enforced by FK, but gives better error message)
    ticket_check = lakebase.run_query(
        f"SELECT ticket_id FROM {TICKETS_TABLE} WHERE ticket_id = %s",
        (ticket_id,)
    )
    if not ticket_check:
        return jsonify({"error": f"Ticket {ticket_id} not found"}), 404
    
    # Insert without specifying message_id - let SERIAL handle it
    # Use RETURNING to get the auto-generated message_id
    with lakebase.get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                INSERT INTO {MESSAGES_TABLE} (ticket_id, message_text, author, created_at)
                VALUES (%s, %s, %s, %s)
                RETURNING message_id
                """,
                (ticket_id, message_text, author, created_at),
            )
            result = cur.fetchone()
            message_id = result["message_id"]
            conn.commit()
    
    return jsonify({
        "message_id": message_id,
        "ticket_id": ticket_id,
        "message_text": message_text,
        "author": author,
        "created_at": created_at.isoformat()
    }), 201


if __name__ == '__main__':
    host = os.getenv('FLASK_RUN_HOST', '0.0.0.0')
    port = int(os.getenv('FLASK_RUN_PORT', 8000))
    app.run(debug=True, host=host, port=port)
    print(f"Flask app running on http://{host}:{port}")