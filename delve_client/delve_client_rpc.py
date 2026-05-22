"""
Generic methods for invoking Delve RPC server methods and interpreting outputs.
"""

from common import LOAD_CFG, STACK_DEPTH

import json
import socket

class DelveClient:
    """
    Wrapper around Delve's RPC client.
    """
    def __init__(self, host: str, port: int):
        print(f"Connecting to Delve at {host}:{port}…")
        # Each call gets a new ID
        self._id = 0
        # Connect to Delve's RPC server
        # Throws OSError if connection fails.
        self._sock = socket.create_connection((host, port))
        # Block indefinitely
        self._sock.settimeout(None)
        # Read responses as bytes; decode as UTF-8 later
        self._reader = self._sock.makefile("rb")

    """
    Format and send RPC call to Delve.
    """
    def _call(self, method: str, params: dict) -> dict:
        self._id += 1
        req = {
            "jsonrpc": "2.0",
            "method":  method,
            "params":  [params],
            "id":      self._id,
        }
        wire = json.dumps(req, separators=(",", ":")).encode() + b"\n"
        self._sock.sendall(wire)

        line = self._reader.readline()
        if not line:
            raise ConnectionError("Delve closed the connection")
        resp = json.loads(line)
        if resp.get("error"):
            raise RuntimeError(f"Delve RPC error [{method}]: {resp['error']}")
        return resp.get("result") or {}


    # --- Breakpoints ---

    """
    Find location in source code of a function name (`loc_string`).
    Returns: list of `Locations`, which include instruction memory addresses
    and source code fine/line information.
    """
    def find_location(self, loc_string: str) -> dict:
        return self._call("RPCServer.FindLocation", {
            "Scope": {"GoroutineID": -1, "Frame": 0, "DeferredCall": 0},
            "Loc":   loc_string,
            "IncludeNonExecutableLines": False,
            "SubstitutePathRules":       None,
        })

    """
    Create a breakpoint at `addr`, returned by `find_location`.
    Note `addr` is a `pc` value returned by `find_location`.
    """
    def create_breakpoint(self, addr: int) -> dict:
        return self._call("RPCServer.CreateBreakpoint", {
            "Breakpoint":   {"addr": addr},
            "TemplateName": "",
        })

    # --- Execution ---

    """
    Given: name of command to execute (e.g., "continue") and, if applicable,
    the associated goroutine ID.
    Returns Delve's response, which includes the new state of the running program.
    """
    def command(self, name: str, goroutine_id: int = -1) -> dict:
        return self._call("RPCServer.Command", {
            "Name":        name,
            "GoroutineID": goroutine_id,
        })


    # --- Stack Tracing ---

    """
    Get current stack trace (up to `depth` frames) of goroutine.
    Returns: list of StackFrame objects
    """
    def stacktrace(self, goroutine_id: int, depth: int = STACK_DEPTH) -> dict:
        """StacktraceIn → StacktraceOut{Locations []api.Stackframe}"""
        return self._call("RPCServer.Stacktrace", {
            "Id":     goroutine_id,
            "Depth":  depth,
            "Full":   False,
            "Defers": False,
            "Opts":   0,
            "Cfg":    LOAD_CFG,
        })

    """
    Get arguments of function call.
    Returns: list of Variable objects, which include name, type, and value.
    """
    def list_function_args(self, goroutine_id: int, frame: int) -> dict:
        return self._call("RPCServer.ListFunctionArgs", {
            "Scope": {"GoroutineID": goroutine_id, "Frame": frame, "DeferredCall": 0},
            "Cfg":   LOAD_CFG,
        })

    """
    List local variables currently available.
    Returns: list of Variable objects.
    """
    def list_local_vars(self, goroutine_id: int, frame: int) -> dict:
        return self._call("RPCServer.ListLocalVars", {
            "Scope": {"GoroutineID": goroutine_id, "Frame": frame, "DeferredCall": 0},
            "Cfg":   LOAD_CFG,
        })

    """
    Evaluate expression `expr` in the current (paused) goroutine and stack frame.
    `expr` is something we'd type into the Delve CLI to read program state, e.g.,
    read the value stored in a variable name.
    """
    def eval_variable(self, goroutine_id: int, frame: int, expr: str) -> dict:
        return self._call("RPCServer.Eval", {
            "Scope": {"GoroutineID": goroutine_id, "Frame": frame, "DeferredCall": 0},
            "Expr":  expr,
            "Cfg":   LOAD_CFG,
        })

    """
    Disassemble instructions from `start_pc` (program counter, presumably returned by `find_location`)
    until the end of its function.
    This can be used to set a breakpoint at a function's return point.
    Returns: list of instructions, including location in source code and raw assembly instruction.
    """
    def disassemble(self, start_pc: int) -> dict:
        """DisassembleIn → DisassembleOut{Disassemble []api.AsmInstruction}
        EndPC=0 tells Delve to disassemble to the end of the containing function."""
        return self._call("RPCServer.Disassemble", {
            "Scope":   {"GoroutineID": -1, "Frame": 0, "DeferredCall": 0},
            "StartPC": start_pc,
            "EndPC":   0, # Disassemble to end of function
            "Flavour": 0,
        })

# --- Breakpoint management ---

"""
Set breakpoint(s) at `func_name`.
Return breakpoint IDs for all breakpoints set.
`name` is used for logging.
"""
def set_breakpoints_for(client: DelveClient, func_name: str, name: str) -> set:
    result = client.find_location(func_name)
    locs = result.get("Locations") or []
    if not locs:
        print(f"  WARNING: no locations found for {func_name!r} — skipping")
        return set()

    ids = set()
    for loc in locs:
        addr = loc.get("pc", 0)
        bp_result = client.create_breakpoint(addr)
        bp = bp_result.get("Breakpoint") or {}
        ids.add(bp.get("id"))
        print(f"  [{name}] Breakpoint {bp.get('id')} at "
              f"{bp.get('file')}:{bp.get('line')} (0x{addr:x}) "
              f"for {func_name!r}")
    return ids

"""
Get PCs for RET instruction(s) in `func_name`.
Used to set breakpoints at function return points, which Delve doesn't support directly.
"""
def _find_return_pcs(client: DelveClient, func_name: str) -> list[int]:
    result = client.find_location(func_name)
    locs = result.get("Locations") or []
    pcs = []
    for loc in locs:
        entry_pc = loc.get("pc", 0)
        if not entry_pc:
            continue
        dis = client.disassemble(entry_pc)
        for instr in dis.get("Disassemble") or []:
            if instr.get("Text", "").strip().lower().startswith("ret"):
                pc = (instr.get("Loc") or {}).get("pc", 0)
                if pc:
                    pcs.append(pc)
    return pcs


"""
Set breakpoints at every RET instruction of func_name.
(Workaround to set return breakpoints.)
`name` is used for logging.
"""
def set_return_breakpoints_for(client: DelveClient, func_name: str, name: str) -> set:
    pcs = _find_return_pcs(client, func_name)
    if not pcs:
        print(f"  WARNING: no return locations found for {func_name!r} — skipping")
        return set()

    ids = set()
    for pc in pcs:
        bp_result = client.create_breakpoint(pc)
        bp = bp_result.get("Breakpoint") or {}
        ids.add(bp.get("id"))
        print(f"  [{name}] Return breakpoint {bp.get('id')} at "
              f"{bp.get('file')}:{bp.get('line')} (0x{pc:x})")
    return ids

"""
Return all function args + local variables for a given stack frame.
"""
def get_all_frame_vars(client: DelveClient, goroutine_id: int, frame: int) -> list:
    result = []
    try:
        r = client.list_function_args(goroutine_id, frame)
        result.extend(r.get("Args") or [])
    except Exception:
        pass
    try:
        r = client.list_local_vars(goroutine_id, frame)
        result.extend(r.get("Variables") or [])
    except Exception:
        pass
    return result

"""
One-line summary of a Delve variable.
"""
def flat_value(v: dict) -> str:
    val = v.get("value", "")
    if val:
        return val
    children = v.get("children") or []
    if not children:
        return f"({v.get('type', '?')})"
    parts = [
        f"{c.get('name')}:{c.get('value', '…')}"
        for c in children
        if c.get("value")
    ]
    if not parts:
        return f"({v.get('type', '?')} …)"
    snippet = " ".join(parts[:5])
    if len(parts) > 5:
        snippet += " …"
    return "{" + snippet + "}"

"""
Recursively print a Delve variable tree.
"""
def print_variable(v: dict, prefix: str, child_prefix: str, depth: int = 0) -> None:
    if v is None or depth > 6:
        return
    name     = v.get("name", "")
    typ      = v.get("type", "")
    val      = v.get("value", "")
    children = v.get("children") or []

    type_str = f" ({typ})" if typ else ""
    if val:
        print(f"{prefix}{name}{type_str} = {val}")
    elif children:
        print(f"{prefix}{name}{type_str}:")
        for child in children:
            print_variable(child, child_prefix, child_prefix + "  ", depth + 1)
    else:
        print(f"{prefix}{name}{type_str}")
