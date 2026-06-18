"""
Delve client that tracks context propagation to associate
each received HTTP message with a subsequent sent HTTP message.

This logic is specific to HTTP because of:
    1. Where we set breakpoints
    2. How we find Context (via http.Request if no explicit Context variable)

Usage:

Terminal 1: start target under delve
    dlv debug --headless --listen=:2345 --api-version=2 .

Terminal 2: run this script
    python3 delve_client/delve_client.py

Terminal 3 (for the ContextBlog example): make a request to the target server
    curl "http://localhost:8080/search?q=golang"

"""

import argparse
import json
import sys

from delve_client_rpc import *
from common import *
from delve_client_fmt import *

class HttpBreakpointIDs:
    """
    Container for Delve breakpoint IDs for HTTP lifecycle events.
    """
    def __init__(self, req_receive_bp_ids: set, req_send_bp_ids: set,
                 resp_send_bp_ids: set, resp_recv_bp_ids: set):
        self.req_receive_bp_ids = req_receive_bp_ids
        self.req_send_bp_ids = req_send_bp_ids
        self.resp_send_bp_ids = resp_send_bp_ids
        self.resp_recv_bp_ids = resp_recv_bp_ids

"""
Set breakpoints for HTTP lifecycle events and return a unique ID for each.
"""
def set_http_breakpoints(client: DelveClient) -> HttpBreakpointIDs:
    req_receive_bp_ids       = set_breakpoints_for(client, HTTP_RECEIVE_FUNC,  "req-received")
    req_send_bp_ids          = set_breakpoints_for(client, HTTP_SEND_FUNC,     "req-sent")
    resp_send_bp_ids      = set_breakpoints_for(client, HTTP_RESPONSE_FUNC, "resp-sent")
    resp_recv_bp_ids = set_breakpoints_for(client, HTTP_RECV_RESPONSE_FUNC, "resp-received")
    return HttpBreakpointIDs(req_receive_bp_ids, req_send_bp_ids, resp_send_bp_ids, resp_recv_bp_ids)


"""
Find the current `Context` using the following approaches (in order of preference):

    1. Look for a `context.Context` variable type in the current stack frame.

    2. Read the `Context` from an `http.Request`
       Requests have a `req.Context()` method that returns associated context.

    3. Read the `Context` from an `http.Response` (server-side)
       We can get the original request from {vname}.req, then use approach (2)
       to get the Context.

    4. Read the `Context` from an `http.requestAndChan`
       Similar to (3), but for the client side.
       The original request is in {vname}.req, then use approach (2).

Try each approach at each stack frame. Backtrace up to `STACK_DEPTH` frames.
"""
def find_and_print_context(client: DelveClient, goroutine_id: int) -> None:
    print("\n┌─ Stack backtrace (searching for context.Context) ────────────")

    # Get backtrace
    try:
        result = client.stacktrace(goroutine_id)
        frames = result.get("Locations") or []
    except Exception as e:
        print(f"│  stacktrace error: {e}")
        print("└──────────────────────────────────────────────────────────────")
        return

    # Loop through frames
    for i, frame in enumerate(frames):
        func_obj  = frame.get("function") or {}
        func_name = func_obj.get("name", "<unknown>")
        print(f"│  [{i:2d}] {func_name}")
        print(f"│       {frame.get("file", "")}:{frame.get("line", 0)}")

        if (_find_and_print_context(client, goroutine_id, i, func_name)):
            break

    print("└──────────────────────────────────────────────────────────────")

"""
TODO there must be a better way to do this?
List of all of the pointers to a parent context.
Must be called iteratively, where `cur` is the path to the current
context variable being probed.
"""
_PARENT_POINTERS = [
    lambda cur: f"({cur}).(*context.valueCtx).Context",
    lambda cur: f"({cur}).(*context.cancelCtx).Context",
    lambda cur: f"({cur}).(*context.timerCtx).cancelCtx.Context",
]

"""
Walk a context chain until reaching a Background or TODO root, then print its address.
Handles valueCtx, cancelCtx, and timerCtx links in the chain.
"""
def find_and_print_root_context(
        client: DelveClient,
        goroutine_id: int,
        frame_id: int,
        expr: str,
        indent: str = "   ",
) -> None:
    cur = expr
    for _ in range(20):
        for get_parent in _PARENT_POINTERS:
            try:
                next_expr = get_parent(cur)
                client.eval_variable(goroutine_id, frame_id, next_expr)
                cur = next_expr
                break
            except Exception:
                continue
        else:
            try:
                v = (client.eval_variable(goroutine_id, frame_id, cur).get("Variable") or {})
                addr = v.get("addr", 0)
                print(f"{indent}root context @ {f'0x{addr:x}' if addr else '?'}")
            except Exception:
                pass
            return


"""
Helper for `find_and_print_context` for a single frame. :
Search variables for a context type, and return
`true` if one is found (and print it). Otherwise, return false.
"""
def _find_and_print_context(
        client: DelveClient,
        goroutine_id: int,
        frame_id: int,
        func_name: str,
) -> bool:
    all_vars = get_all_frame_vars(client, goroutine_id, frame_id)

    # Strategy 1: explicit context.Context variable.
    for v in all_vars:
        ty = v.get("type", "")
        if ty.lstrip("*") in CONTEXT_TYPES:
            print(f"Context variable found: {v.get('name')}  ({v.get('type')})")
            print_variable(v, "  ", "    ")
            find_and_print_root_context(client, goroutine_id, frame_id, v.get('name'))
            return True

    # Strategy 2: *http.Request argument — read its embedded .ctx.
    for v in all_vars:
        if v.get("type", "") in ("*net/http.Request", "net/http.Request"):
            vname = v.get("name", "")
            try:
                r = client.eval_variable(goroutine_id, frame_id, f"{vname}.ctx")
                ctx_v = r.get("Variable") or {}
                if ctx_v.get("type"):
                    print("│")
                    print(f"└─ Context from {vname}.ctx in frame {frame_id}: {func_name}")
                    print(f"   type: {ctx_v.get('type')}")
                    print_variable(ctx_v, "   ", "     ")
                    find_and_print_root_context(client, goroutine_id, frame_id, f"{vname}.ctx")
                    return True
            except Exception:
                pass

    # Strategy 3: *net/http.response receiver (server-side) — the original
    # request and its context are reachable via w.req.ctx.
    for v in all_vars:
        if v.get("type", "") in ("*net/http.response", "net/http.response"):
            vname = v.get("name", "")
            try:
                r = client.eval_variable(goroutine_id, frame_id, f"{vname}.req.ctx")
                ctx_v = r.get("Variable") or {}
                if ctx_v.get("type"):
                    print("│")
                    print(f"└─ Context from {vname}.req.ctx in frame {frame_id}: {func_name}")
                    print(f"   type: {ctx_v.get('type')}")
                    print_variable(ctx_v, "   ", "     ")
                    find_and_print_root_context(client, goroutine_id, frame_id, f"{vname}.req.ctx")
                    return True
            except Exception:
                pass

    # Strategy 4: net/http.requestAndChan value (client response-read path)
    # — the triggering request and its context live in rc.treq.Request.ctx.
    for v in all_vars:
        if v.get("type", "") in ("net/http.requestAndChan",
                                    "*net/http.requestAndChan"):
            vname = v.get("name", "")
            try:
                r = client.eval_variable(goroutine_id, frame_id,
                                            f"{vname}.treq.Request.ctx")
                ctx_v = r.get("Variable") or {}
                if ctx_v.get("type"):
                    print("│")
                    print(f"└─ Context from {vname}.treq.Request.ctx "
                            f"in frame {frame_id}: {func_name}")
                    print(f"   type: {ctx_v.get('type')}")
                    print_variable(ctx_v, "   ", "     ")
                    find_and_print_root_context(client, goroutine_id, frame_id, f"{vname}.treq.Request.ctx")
                    return True
            except Exception:
                pass

    return False # No context found in this frame


def _collect_root_context_addr(
        client: DelveClient,
        goroutine_id: int,
        frame_id: int,
        expr: str,
) -> str:
    """Walk context chain and return the root context address as a hex string."""
    cur = expr
    for _ in range(20):
        for get_parent in _PARENT_POINTERS:
            try:
                next_expr = get_parent(cur)
                client.eval_variable(goroutine_id, frame_id, next_expr)
                cur = next_expr
                break
            except Exception:
                continue
        else:
            try:
                v = (client.eval_variable(goroutine_id, frame_id, cur).get("Variable") or {})
                addr = v.get("addr", 0)
                return f"0x{addr:x}" if addr else "?"
            except Exception:
                return "?"
    return "?"


def _collect_context(
        client: DelveClient,
        goroutine_id: int,
        frame_id: int,
        func_name: str,
) -> dict | None:
    """Return a dict describing the context found in this frame, or None."""
    all_vars = get_all_frame_vars(client, goroutine_id, frame_id)

    for v in all_vars:
        ty = v.get("type", "")
        if ty.lstrip("*") in CONTEXT_TYPES:
            return {
                "frame_index": frame_id,
                "func_name": func_name,
                "source": v.get("name"),
                "type": ty,
                "root_addr": _collect_root_context_addr(client, goroutine_id, frame_id, v.get("name")),
            }

    for v in all_vars:
        if v.get("type", "") in ("*net/http.Request", "net/http.Request"):
            vname = v.get("name", "")
            try:
                r = client.eval_variable(goroutine_id, frame_id, f"{vname}.ctx")
                ctx_v = r.get("Variable") or {}
                if ctx_v.get("type"):
                    return {
                        "frame_index": frame_id,
                        "func_name": func_name,
                        "source": f"{vname}.ctx",
                        "type": ctx_v.get("type"),
                        "root_addr": _collect_root_context_addr(client, goroutine_id, frame_id, f"{vname}.ctx"),
                    }
            except Exception:
                pass

    for v in all_vars:
        if v.get("type", "") in ("*net/http.response", "net/http.response"):
            vname = v.get("name", "")
            try:
                r = client.eval_variable(goroutine_id, frame_id, f"{vname}.req.ctx")
                ctx_v = r.get("Variable") or {}
                if ctx_v.get("type"):
                    return {
                        "frame_index": frame_id,
                        "func_name": func_name,
                        "source": f"{vname}.req.ctx",
                        "type": ctx_v.get("type"),
                        "root_addr": _collect_root_context_addr(client, goroutine_id, frame_id, f"{vname}.req.ctx"),
                    }
            except Exception:
                pass

    for v in all_vars:
        if v.get("type", "") in ("net/http.requestAndChan", "*net/http.requestAndChan"):
            vname = v.get("name", "")
            try:
                r = client.eval_variable(goroutine_id, frame_id, f"{vname}.treq.Request.ctx")
                ctx_v = r.get("Variable") or {}
                if ctx_v.get("type"):
                    return {
                        "frame_index": frame_id,
                        "func_name": func_name,
                        "source": f"{vname}.treq.Request.ctx",
                        "type": ctx_v.get("type"),
                        "root_addr": _collect_root_context_addr(client, goroutine_id, frame_id, f"{vname}.treq.Request.ctx"),
                    }
            except Exception:
                pass

    return None


def collect_context(client: DelveClient, goroutine_id: int) -> dict | None:
    """Search the stack and return a dict with context info, or None if not found."""
    try:
        result = client.stacktrace(goroutine_id)
        frames = result.get("Locations") or []
    except Exception:
        return None

    frames_visited = []
    for i, frame in enumerate(frames):
        func_obj  = frame.get("function") or {}
        func_name = func_obj.get("name", "<unknown>")
        frames_visited.append({"index": i, "func": func_name,
                                "file": frame.get("file", ""),
                                "line": frame.get("line", 0)})
        ctx = _collect_context(client, goroutine_id, i, func_name)
        if ctx is not None:
            ctx["frames_searched"] = frames_visited
            return ctx

    return {"frames_searched": frames_visited}


"""
Entry-point for the Delve client.
"""
def main() -> None:

    # ---- Set up Delve client connection ----

    parser = argparse.ArgumentParser(
        description="Inspect context and message on every HTTP send and receive"
    )
    parser.add_argument(
        "--addr",
        default="localhost:2345",
        help="Delve headless server address (default: localhost:2345)"
    )
    parser.add_argument(
        "--output",
        metavar="FILE",
        help="Path to a JSON Lines file to append events to (one JSON object per line)"
    )
    args = parser.parse_args()
    host, _, port_str = args.addr.rpartition(":")

    out_file = open(args.output, "a") if args.output else None

    try:
        client = DelveClient(host or "localhost", int(port_str))
    except OSError as e:
        sys.exit(f"Cannot connect to Delve: {e}\n"
                 "Is Delve running?  "
                 "dlv debug --headless --listen=:2345 --api-version=2 .")

    print("Setting breakpoints:")
    http_bp_ids = set_http_breakpoints(client)
    print("Waiting for HTTP events… (Ctrl-C to stop)\n")

    # ---- Main control loop ----
    while True:
        try:
            result = client.command("continue")
            state = result.get("State") or {}
        except KeyboardInterrupt:
            print("\nStopping.")
            if out_file:
                out_file.close()
            break
        except Exception as e:
            sys.exit(f"Error continuing execution: {e}")

        if state.get("exited"):
            print(f"\nProcess exited (status {state.get('exitStatus', '?')})")
            break

        err = state.get("Err")
        if err:
            print(f"Debugger error: {err}", file=sys.stderr)
            break

        thread = state.get("currentThread") or {}
        goroutine_id = thread.get("goroutineID", -1)
        if goroutine_id == 0:
            goroutine_id = -1

        # If no error, we hit a breakpoint.
        bp_id = (thread.get("breakPoint") or {}).get("id")
        if bp_id in http_bp_ids.req_receive_bp_ids:
            kind = "Request received"
        elif bp_id in http_bp_ids.req_send_bp_ids:
            kind = "Request sent"
        elif bp_id in http_bp_ids.resp_send_bp_ids:
            kind = "Response sent"
        elif bp_id in http_bp_ids.resp_recv_bp_ids:
            kind = "Response received"
        else:
            kind = "Unknown"

        # Print breakpoint info ID (TODO make this more useful)
        print("╔══════════════════════════════════════════════════════════════╗")
        print(f"║  HTTP {kind} — goroutine {goroutine_id}, thread {thread.get('id', '?')}")
        print(f"║  {thread.get('file', '?')}:{thread.get('line', '?')}")
        print("╚══════════════════════════════════════════════════════════════╝")

        # Handle breakpoint: get message
        if bp_id in http_bp_ids.req_receive_bp_ids:
            print_http_request_recvd(client, goroutine_id)
            msg_data = collect_http_request_recvd(client, goroutine_id) if out_file else None
        elif bp_id in http_bp_ids.req_send_bp_ids:
            print_http_request_sent(client, goroutine_id)
            msg_data = collect_http_request_sent(client, goroutine_id) if out_file else None
        elif bp_id in http_bp_ids.resp_send_bp_ids:
            print_http_response_sent(client, goroutine_id)
            msg_data = collect_http_response_sent(client, goroutine_id) if out_file else None
        elif bp_id in http_bp_ids.resp_recv_bp_ids:
            print_http_response_recvd(client, goroutine_id)
            msg_data = collect_http_response_recvd(client, goroutine_id) if out_file else None
        else:
            msg_data = None

        # Handle breakpoint: get context
        find_and_print_context(client, goroutine_id)
        ctx_data = collect_context(client, goroutine_id) if out_file else None

        # Write event to JSON Lines output file
        if out_file is not None:
            event = {
                "kind": kind,
                "goroutine_id": goroutine_id,
                "thread_id": thread.get("id"),
                "file": thread.get("file"),
                "line": thread.get("line"),
                "message": msg_data,
                "context": ctx_data,
            }
            out_file.write(json.dumps(event) + "\n")
            out_file.flush()

        # Newline before resuming execution
        print()

if __name__ == "__main__":
    main()
