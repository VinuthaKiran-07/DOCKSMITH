"""
Docksmithfile parser.
Parses Docksmithfile into a list of instructions.
"""

import json
import re
from dataclasses import dataclass
from typing import List, Optional


@dataclass
class Instruction:
    type: str
    args: dict
    line_number: int
    raw_text: str


class ParseError(Exception):
    def __init__(self, message: str, line_number: int):
        self.message = message
        self.line_number = line_number
        super().__init__(f"Line {line_number}: {message}")


def parse_docksmithfile(content: str) -> List[Instruction]:
    instructions = []
    lines = content.strip().split("\n")

    for i, line in enumerate(lines, start=1):
        line = line.strip()

        if not line or line.startswith("#"):
            continue

        instruction = parse_instruction(line, i)
        if instruction:
            instructions.append(instruction)

    return instructions


def parse_instruction(line: str, line_number: int) -> Optional[Instruction]:
    parts = line.split(None, 1)
    if not parts:
        return None

    cmd = parts[0].upper()
    args_str = parts[1] if len(parts) > 1 else ""
    raw_text = line

    if cmd == "FROM":
        return parse_from(args_str, line_number, raw_text)
    elif cmd == "COPY":
        return parse_copy(args_str, line_number, raw_text)
    elif cmd == "RUN":
        return parse_run(args_str, line_number, raw_text)
    elif cmd == "WORKDIR":
        return parse_workdir(args_str, line_number, raw_text)
    elif cmd == "ENV":
        return parse_env(args_str, line_number, raw_text)
    elif cmd == "CMD":
        return parse_cmd(args_str, line_number, raw_text)
    else:
        raise ParseError(f"Unknown instruction: {cmd}", line_number)


def parse_from(args: str, line_number: int, raw_text: str) -> Instruction:
    if not args:
        raise ParseError("FROM requires an image name", line_number)

    if ":" in args:
        image, tag = args.rsplit(":", 1)
    else:
        image = args
        tag = "latest"

    return Instruction(
        type="FROM",
        args={"image": image, "tag": tag},
        line_number=line_number,
        raw_text=raw_text,
    )


def parse_copy(args: str, line_number: int, raw_text: str) -> Instruction:
    parts = args.split()
    if len(parts) < 2:
        raise ParseError("COPY requires source and destination", line_number)

    src = parts[0]
    dest = parts[1]

    return Instruction(
        type="COPY",
        args={"src": src, "dest": dest},
        line_number=line_number,
        raw_text=raw_text,
    )


def parse_run(args: str, line_number: int, raw_text: str) -> Instruction:
    if not args:
        raise ParseError("RUN requires a command", line_number)

    return Instruction(
        type="RUN",
        args={"command": args},
        line_number=line_number,
        raw_text=raw_text,
    )


def parse_workdir(args: str, line_number: int, raw_text: str) -> Instruction:
    if not args:
        raise ParseError("WORKDIR requires a path", line_number)

    return Instruction(
        type="WORKDIR",
        args={"path": args},
        line_number=line_number,
        raw_text=raw_text,
    )


def parse_env(args: str, line_number: int, raw_text: str) -> Instruction:
    if "=" not in args:
        raise ParseError("ENV requires KEY=VALUE format", line_number)

    key, value = args.split("=", 1)

    return Instruction(
        type="ENV",
        args={"key": key.strip(), "value": value.strip()},
        line_number=line_number,
        raw_text=raw_text,
    )


def parse_cmd(args: str, line_number: int, raw_text: str) -> Instruction:
    if not args:
        raise ParseError("CMD requires arguments", line_number)

    try:
        cmd_array = json.loads(args)
        if not isinstance(cmd_array, list):
            raise ParseError("CMD must be a JSON array", line_number)
    except json.JSONDecodeError:
        raise ParseError("CMD must be a JSON array", line_number)

    return Instruction(
        type="CMD",
        args={"cmd": cmd_array},
        line_number=line_number,
        raw_text=raw_text,
    )
