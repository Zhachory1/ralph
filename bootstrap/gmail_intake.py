"""Discover newly labeled Gmail messages without reading their bodies."""

from datetime import datetime, timezone
from email.utils import getaddresses
import re
import sys
from zoneinfo import ZoneInfo

from bootstrap.correspondence_intake import ProviderNotFound, digest, main as intake_main, validate_common


def validate_config(config):
    validate_common(config)
    if (set(config) != {"workspace_id", "owner_user_id", "worker_agent_id", "owner_email",
                        "google_config_dir", "label_id"}
            or not isinstance(config["label_id"], str)
            or not re.fullmatch(r"[A-Za-z0-9_-]{1,200}", config["label_id"])):
        raise ValueError("invalid Gmail configuration")


def history_id(value):
    if not isinstance(value, str) or not re.fullmatch(r"[1-9][0-9]*", value):
        raise ValueError("invalid Gmail history ID")
    return int(value)


def discover(google, config, cursor):
    labels = google("gmail", "users", "labels", "list", params={"userId": "me"})
    if not isinstance(labels, dict) or not isinstance(labels.get("labels"), list):
        raise ValueError("invalid Gmail labels")
    matches = [label for label in labels["labels"]
               if isinstance(label, dict) and label.get("id") == config["label_id"]]
    if len(matches) != 1 or matches[0].get("name") != "reply soon":
        raise ValueError("configured Gmail label mismatch")
    observed = datetime.now(timezone.utc)
    profile = google("gmail", "users", "getProfile", params={"userId": "me"})
    if (not isinstance(profile, dict) or not isinstance(profile.get("emailAddress"), str)
            or profile["emailAddress"].lower() != config["owner_email"].lower()):
        raise ValueError("Gmail account mismatch")
    upper = history_id(profile.get("historyId"))
    next_cursor = {"history_id": str(upper), "observed_at": observed.isoformat()}
    if cursor is None:
        return next_cursor, []
    if not isinstance(cursor, dict) or set(cursor) != {"history_id", "observed_at"}:
        raise ValueError("invalid Gmail cursor")
    lower = history_id(cursor["history_id"])
    try:
        lower_time = datetime.fromisoformat(cursor["observed_at"])
        if lower_time.tzinfo is None or lower_time > observed or lower > upper:
            raise ValueError("invalid Gmail cursor")
    except (TypeError, ValueError):
        raise ValueError("invalid Gmail cursor") from None

    ids = set()
    tokens = set()
    token = None
    addition_count = 0
    for _ in range(100):
        params = {"userId": "me", "startHistoryId": str(lower), "historyTypes": ["labelAdded"],
                  "maxResults": 100}
        if token is not None:
            params["pageToken"] = token
        page = google("gmail", "users", "history", "list", params=params)
        if (not isinstance(page, dict) or not isinstance(page.get("history", []), list)
                or len(page.get("history", [])) > 100):
            raise ValueError("invalid Gmail history")
        for event in page.get("history", []):
            if not isinstance(event, dict):
                raise ValueError("invalid Gmail history event")
            event_id = history_id(event.get("id"))
            additions = event.get("labelsAdded", [])
            if not isinstance(additions, list):
                raise ValueError("invalid Gmail label event")
            addition_count += len(additions)
            if addition_count > 10000:
                raise ValueError("Gmail event limit exceeded")
            for addition in additions:
                if (not isinstance(addition, dict) or not isinstance(addition.get("labelIds"), list)
                        or not all(isinstance(label, str) for label in addition["labelIds"])
                        or not isinstance(addition.get("message"), dict)):
                    raise ValueError("invalid Gmail label event")
                message_id = addition["message"].get("id")
                if not isinstance(message_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,200}", message_id):
                    raise ValueError("invalid Gmail message ID")
                if lower < event_id <= upper and config["label_id"] in addition["labelIds"]:
                    ids.add(message_id)
        token = page.get("nextPageToken")
        if token is None:
            break
        if not isinstance(token, str) or not token or len(token) > 4096 or token in tokens:
            raise ValueError("invalid Gmail page token")
        tokens.add(token)
    else:
        raise ValueError("Gmail page limit exceeded")

    sources = []
    for message_id in sorted(ids):
        try:
            message = google("gmail", "users", "messages", "get",
                             params={"userId": "me", "id": message_id, "format": "minimal"})
        except ProviderNotFound:
            continue
        if (not isinstance(message, dict) or message.get("id") != message_id
                or not isinstance(message.get("threadId"), str)
                or not re.fullmatch(r"[A-Za-z0-9_-]{1,200}", message["threadId"])
                or not isinstance(message.get("labelIds"), list)
                or not all(isinstance(label, str) for label in message["labelIds"])):
            raise ValueError("invalid Gmail message")
        current = message["labelIds"]
        if config["label_id"] not in current or "SENT" in current or "DRAFT" in current:
            continue
        try:
            metadata = google("gmail", "users", "messages", "get",
                              params={"userId": "me", "id": message_id, "format": "metadata",
                                      "metadataHeaders": ["From"]})
        except ProviderNotFound:
            continue
        if (not isinstance(metadata, dict) or metadata.get("id") != message_id
                or not isinstance(metadata.get("payload"), dict)
                or not isinstance(metadata["payload"].get("headers"), list)):
            raise ValueError("invalid Gmail sender metadata")
        headers = metadata["payload"]["headers"]
        if any(not isinstance(header, dict) or not isinstance(header.get("name"), str)
               or not isinstance(header.get("value"), str) for header in headers):
            raise ValueError("invalid Gmail sender metadata")
        from_values = [h["value"] for h in headers if h["name"].lower() == "from"]
        addresses = getaddresses(from_values)
        if len(from_values) != 1 or len(addresses) != 1 or not addresses[0][1]:
            raise ValueError("invalid Gmail sender")
        if addresses[0][1].lower() == config["owner_email"].lower():
            continue
        ny = ZoneInfo("America/New_York")
        lower_ny = lower_time.astimezone(ny)
        upper_ny = datetime.now(timezone.utc).astimezone(ny)
        ambiguous = lower_ny.date() != upper_ny.date()
        text = (f"Draft a reply to Gmail message `{message_id}` in its existing thread "
                f"`{message['threadId']}`. Use the worker's `RALPH_GMAIL_CONFIG_DIR` and "
                f"verify the current `reply soon` label ID `{config['label_id']}`. "
                f"Account SHA-256 (lowercase email): `{digest(config['owner_email'].lower())}`. "
                "Verify it matches the privately configured `RALPH_GMAIL_OWNER_EMAIL` and "
                "the authenticated Gmail profile email before acting. Remove other credential "
                "overrides; run gws from `/` only if `/.env` does not exist, including as a symlink. "
                f"Label observation lower bound: {lower_ny.isoformat()}; this is not the label time. "
                f"{'The observation interval crosses New York midnight; the label day is ambiguous.' if ambiguous else 'The observed interval remains within one New York day; the exact label time is unknown.'} "
                "Verify the account, current label, thread, and assignment before acting. Work directly "
                "without dispatching other agents. Use `gws gmail +reply --message-id <message-id> "
                "--body <reply> --draft`; verify the draft. Never send. The owner reviews and sends personally.")
        sources.append((message_id, text))
    return next_cursor, sources


if __name__ == "__main__":
    sys.exit(intake_main("gmail", validate_config, discover))
