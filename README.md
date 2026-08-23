# DOCKSMITH

A simplified Docker-like build and runtime system built from scratch.

## Overview

Docksmith implements three core components:
1. **Build System** - Parses Docksmithfile and executes build instructions
2. **Build Cache** - Deterministic, content-addressed cache for layer reuse
3. **Container Runtime** - Process isolation for running containers

## Installation

### Prerequisites
- Python 3.10 or higher
- Linux (for full container isolation) or WSL2 on Windows

### Step-by-Step Installation

1. **Clone the repository:**
   ```bash
   git clone https://github.com/vinuthakiran/DOCKSMITH.git
   cd DOCKSMITH
   ```

2. **Install in development mode:**
   ```bash
   pip install -e .
   ```

3. **Verify installation:**
   ```bash
   python -m docksmith --version
   ```

4. **Import base images (required once):**
   ```bash
   python scripts/import_base_image.py
   ```
   
   This downloads Alpine Linux 3.18 mini rootfs and imports it into the local store at `~/.docksmith/`.

## CLI Commands

### `docksmith build`

Build an image from a Docksmithfile.

```bash
docksmith build -t <name:tag> <context> [options]
```

**Arguments:**
| Argument | Description |
|----------|-------------|
| `context` | Path to the build context directory containing Docksmithfile |

**Options:**
| Option | Description |
|--------|-------------|
| `-t, --tag` | Image name and tag (format: `name:tag`). Required. |
| `--no-cache` | Skip all cache lookups and writes. Rebuilds all layers. |

**Examples:**
```bash
# Build with tag
docksmith build -t myapp:latest .

# Build without cache
docksmith build -t myapp:v1.0 . --no-cache

# Build from specific directory
docksmith build -t myapp:latest ./src/app
```

**Output:**
- Shows each build step with cache status (`[CACHE HIT]` or `[CACHE MISS]`)
- Displays timing for each layer-producing instruction
- Reports final image digest on success

---

### `docksmith images`

List all images in the local store.

```bash
docksmith images
```

**Output columns:**
| Column | Description |
|--------|-------------|
| NAME | Image name |
| TAG | Image tag |
| ID | First 12 characters of the image digest |
| CREATED | ISO-8601 timestamp when image was created |

**Example output:**
```
NAME                TAG              ID               CREATED
----------------------------------------------------------------------------
alpine              3.18             df2d4a325f8c     2026-03-21T17:00:03+00:00
myapp               latest           a4e2e6969198     2026-03-21T18:07:43+00:00
```

---

### `docksmith rmi`

Remove an image from the local store.

```bash
docksmith rmi <image>
```

**Arguments:**
| Argument | Description |
|----------|-------------|
| `image` | Image name with tag (format: `name:tag`) |

**Behavior:**
- Removes the image manifest from `~/.docksmith/images/`
- Deletes all layer files associated with the image
- Note: If multiple images share a layer, deleting one image removes the shared layer file

**Examples:**
```bash
# Remove image
docksmith rmi myapp:latest

# Remove specific version
docksmith rmi myapp:v1.0
```

---

### `docksmith run`

Run a container from an image.

```bash
docksmith run <image> [cmd] [options]
```

**Arguments:**
| Argument | Description |
|----------|-------------|
| `image` | Image name with tag (format: `name:tag`) |
| `cmd` | Optional command to run (overrides image CMD) |

**Options:**
| Option | Description |
|--------|-------------|
| `-e, --env` | Environment variable override (format: `KEY=VALUE`). Can be repeated. |

**Examples:**
```bash
# Run with default CMD
docksmith run myapp:latest

# Run with custom command
docksmith run myapp:latest "echo hello"

# Run with env override
docksmith run -e MESSAGE=Hello myapp:latest

# Run with multiple env overrides
docksmith run -e KEY1=value1 -e KEY2=value2 myapp:latest

# Run with custom command and env
docksmith run -e DEBUG=true myapp:latest "ls -la /app"
```

**Behavior:**
- Extracts all image layers to a temporary directory
- Sets up process isolation (Linux namespaces, chroot, or path translation fallback)
- Injects environment variables from image config and `-e` overrides
- Sets working directory from image config
- Executes the command and waits for completion
- Prints exit code on completion
- Cleans up temporary directory after execution

---

## Docksmithfile Instructions

Docksmithfile supports 6 instructions:

### `FROM`

Specify the base image.

```dockerfile
FROM <image>[:<tag>]
```

- Loads the base image from the local store
- Inherits all layers and config from the base
- Fails if image not found locally

**Example:**
```dockerfile
FROM alpine:3.18
```

---

### `COPY`

Copy files from build context into the image.

```dockerfile
COPY <src> <dest>
```

- Supports glob patterns (`*` and `**`)
- Creates missing directories
- Produces a layer containing only new/modified files

**Examples:**
```dockerfile
# Copy single file
COPY main.py /app/main.py

# Copy all files from current directory
COPY . /app

# Copy with glob pattern
COPY src/*.py /app/
```

---

### `RUN`

Execute a command inside the image filesystem.

```dockerfile
RUN <command>
```

- Command runs in isolation (not on host)
- Produces a layer containing only changed files
- Environment variables from ENV instructions are available

**Examples:**
```dockerfile
RUN pip install -r requirements.txt
RUN echo "build complete"
```

---

### `WORKDIR`

Set the working directory for subsequent instructions.

```dockerfile
WORKDIR <path>
```

- Does not produce a layer
- Affects COPY, RUN instructions
- Creates directory if it doesn't exist

**Example:**
```dockerfile
WORKDIR /app
COPY . .
RUN python main.py
```

---

### `ENV`

Set environment variables in the image.

```dockerfile
ENV <key>=<value>
```

- Does not produce a layer
- Variables are available in RUN instructions during build
- Variables are injected at runtime

**Examples:**
```dockerfile
ENV APP_ENV=production
ENV PATH=/app/bin:$PATH
```

---

### `CMD`

Set the default command for containers.

```dockerfile
CMD ["executable", "arg1", "arg2"]
```

- JSON array format required
- Does not produce a layer
- Can be overridden at runtime

**Example:**
```dockerfile
CMD ["python", "main.py"]
```

---

## Build Cache

The cache system ensures reproducible, fast builds:

### Cache Key Components

For each layer-producing instruction (COPY, RUN), the cache key includes:
1. Digest of previous layer (or base image manifest digest)
2. Full instruction text as written in Docksmithfile
3. Current WORKDIR value
4. Current ENV state (sorted key=value pairs)
5. For COPY: SHA-256 of each source file's content

### Cache Behavior

| Situation | Behavior |
|-----------|----------|
| Cache hit | Reuses layer, skips execution, prints `[CACHE HIT]` |
| Cache miss | Executes instruction, stores layer, prints `[CACHE MISS]` |
| Cascade | Once any step is a miss, all subsequent steps are misses |

### Invalidation Triggers

| Trigger | Scope |
|---------|-------|
| Source file changed | That COPY step and all below |
| Instruction text changed | That step and all below |
| FROM image changed | All layer-producing steps |
| Layer file missing from disk | That step and all below |
| WORKDIR changed | That step and all below |
| ENV changed | That step and all below |

---

## State Directory

All state is stored in `~/.docksmith/`:

```
~/.docksmith/
├── images/          # Image manifests (JSON files)
│   ├── alpine_3.18.json
│   └── myapp_latest.json
├── layers/          # Content-addressed layer tar files
│   ├── 6cacb8cd661caef...
│   └── 8f80779c8ff8acbd...
└── cache/           # Cache index entries
    ├── a1b2c3d4e5f6...
    └── ...
```

---

## Sample App

A sample application is included in `sample-app/`:

```dockerfile
# sample-app/Docksmithfile
FROM alpine:3.18
WORKDIR /app
COPY . /app
ENV MESSAGE=Hello
ENV APP_NAME=Docksmith
CMD ["sh", "/app/main.sh"]
```

**Build and run:**
```bash
# Build
python -m docksmith build -t myapp:latest sample-app

# Run
python -m docksmith run myapp:latest

# Run with env override
python -m docksmith run -e MESSAGE=World myapp:latest
```

---

## Container Isolation

### Linux
- Uses `unshare` for namespace isolation (mount, UTS, IPC, network, PID)
- Falls back to `chroot` if namespaces unavailable
- Falls back to `proot` if chroot unavailable

### WSL / Limited Environments
- Path translation for commands
- Warning displayed when full isolation unavailable
- Works for testing but not production isolation

---

## Project Structure

```
src/docksmith/
├── __init__.py        # Package initialization
├── __main__.py        # Entry point for python -m docksmith
├── cli/
│   └── __init__.py    # CLI commands (Click)
├── parser/
│   └── __init__.py    # Docksmithfile parser
├── builder/
│   └── __init__.py    # Build orchestration
├── image/
│   └── __init__.py    # Image/layer management
├── cache/
│   └── __init__.py    # Build cache
├── runtime/
│   └── __init__.py    # Container execution
└── state/
    └── __init__.py    # State directory management

tests/
├── test_parser.py     # Parser unit tests
└── test_image.py      # Image format tests

sample-app/            # Sample application
scripts/
└── import_base_image.py  # Base image import utility
```

---

## Requirements

- Python 3.10+
- Linux (for full container isolation)
- WSL2 on Windows (limited isolation)

---

## Limitations

Out of scope for this implementation:
- Networking
- Image registries
- Resource limits
- Multi-stage builds
- Bind mounts
- Detached containers
- Daemon processes
- EXPOSE, VOLUME, ADD, ARG, ENTRYPOINT, SHELL instructions
