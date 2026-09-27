from pathlib import Path


def parse_messages(messages):
    response = ""
    for msg in messages:
        role = msg.get("role")
        content = msg.get("content")
        # Skip messages without textual content (e.g. assistant tool-call
        # messages that carry `tool_calls` but no `content` key).
        if content is None:
            continue
        if role == "system":
            response += f"system: {content}\n"
        elif role == "user":
            response += f"user: {content}\n"
        elif role == "assistant":
            response += f"assistant: {content}\n"
    return response


def ctrate_workspace(workspace_dir: str, sql_dir: str):
    if not Path(workspace_dir).exists():
        Path(workspace_dir).mkdir(parents=True, exist_ok=True)
    if not Path(sql_dir).exists():
        Path(sql_dir).mkdir(parents=True, exist_ok=True)
