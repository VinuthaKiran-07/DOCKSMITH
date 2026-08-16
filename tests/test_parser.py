"""Tests for the Docksmith parser."""

import pytest
from docksmith.parser import (
    parse_docksmithfile,
    parse_instruction,
    ParseError,
)


def test_parse_from():
    result = parse_instruction("FROM alpine:3.18", 1)
    assert result.type == "FROM"
    assert result.args["image"] == "alpine"
    assert result.args["tag"] == "3.18"


def test_parse_from_no_tag():
    result = parse_instruction("FROM ubuntu", 1)
    assert result.type == "FROM"
    assert result.args["image"] == "ubuntu"
    assert result.args["tag"] == "latest"


def test_parse_copy():
    result = parse_instruction("COPY . /app", 1)
    assert result.type == "COPY"
    assert result.args["src"] == "."
    assert result.args["dest"] == "/app"


def test_parse_run():
    result = parse_instruction("RUN echo hello", 1)
    assert result.type == "RUN"
    assert result.args["command"] == "echo hello"


def test_parse_workdir():
    result = parse_instruction("WORKDIR /app", 1)
    assert result.type == "WORKDIR"
    assert result.args["path"] == "/app"


def test_parse_env():
    result = parse_instruction("ENV MY_VAR=value", 1)
    assert result.type == "ENV"
    assert result.args["key"] == "MY_VAR"
    assert result.args["value"] == "value"


def test_parse_cmd():
    result = parse_instruction('CMD ["python", "main.py"]', 1)
    assert result.type == "CMD"
    assert result.args["cmd"] == ["python", "main.py"]


def test_parse_unknown_instruction():
    with pytest.raises(ParseError) as exc_info:
        parse_instruction("UNKNOWN arg", 1)
    assert "Unknown instruction" in str(exc_info.value)


def test_parse_docksmithfile():
    content = """
FROM alpine:3.18
WORKDIR /app
COPY . /app
RUN echo hello
ENV MY_VAR=value
CMD ["python", "main.py"]
"""
    result = parse_docksmithfile(content)
    assert len(result) == 6
    assert result[0].type == "FROM"
    assert result[1].type == "WORKDIR"
    assert result[2].type == "COPY"
    assert result[3].type == "RUN"
    assert result[4].type == "ENV"
    assert result[5].type == "CMD"


def test_parse_with_comments():
    content = """
# This is a comment
FROM alpine:3.18
# Another comment
WORKDIR /app
"""
    result = parse_docksmithfile(content)
    assert len(result) == 2
