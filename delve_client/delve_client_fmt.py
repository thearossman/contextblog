"""
Printing and formatting helpers for HTTP messages.
"""

from delve_client_rpc import *

# TODO change to JSON, reformat, take out unneeded info


def _eval_flat(client: DelveClient, goroutine_id: int, frame: int, expr: str):
    """Evaluate expr and return its flat string value, or an error string."""
    try:
        result = client.eval_variable(goroutine_id, frame, expr)
        return flat_value(result.get("Variable") or {})
    except Exception as e:
        return f"<error: {e}>"

"""
Print a received HTTP request.
Assumes that the breakpoint is hit in (serverHandler.ServeHTTP) and that the *http.Request is
in frame 0 as the parameter named 'req'.
"""
def print_http_request_recvd(client: DelveClient, goroutine_id: int) -> None:
    print("\n┌─ HTTP Request (received by server) ─────────────────────────")

    summary_exprs = [
        "req.Method",
        "req.URL.Path",
        "req.URL.RawQuery",
        "req.Header",
        "req.RemoteAddr",
        "req.Proto",
    ]
    for expr in summary_exprs:
        try:
            result = client.eval_variable(goroutine_id, 0, expr)
            v = result.get("Variable") or {}
            print(f"│  {expr:<26} = {flat_value(v)}")
        except Exception as e:
            print(f"│  {expr}: {e}")

    print("└──────────────────────────────────────────────────────────────")


"""
Print an HTTP request being sent by the client.
Assumes that the breakpoint is in the roundTrip function and that
the *http.Request is in frame 0 as the parameter named 'req'.
"""
def print_http_request_sent(client: DelveClient, goroutine_id: int) -> None:
    print("\n┌─ HTTP Request (message being sent) ─────────────────────────")

    # Print individual fields first for a quick summary.
    summary_exprs = [
        "req.Method",
        "req.URL.Scheme",
        "req.URL.Host",
        "req.URL.Path",
        "req.URL.RawQuery",
        "req.Header",
    ]
    for expr in summary_exprs:
        try:
            result = client.eval_variable(goroutine_id, 0, expr)
            v = result.get("Variable") or {}
            print(f"│  {expr:<26} = {flat_value(v)}")
        except Exception as e:
            print(f"│  {expr}: {e}")

    print("└──────────────────────────────────────────────────────────────")

"""
Print HTTP response sent.
Assumes that the breakpoint is hit in (*response).WriteHeader and:
- The response struct is in frame 0 as the receiver 'w' (has headers and original requests)
- The HTTP status code being sent is parameter as 'code'
"""
def print_http_response_sent(client: DelveClient, goroutine_id: int) -> None:
    print("\n┌─ HTTP Response (message being sent) ────────────────────────")

    summary_exprs = [
        "code",
        "w.handlerHeader",
        "w.req.Method",
        "w.req.URL.Path",
        "w.req.URL.RawQuery",
    ]
    for expr in summary_exprs:
        try:
            result = client.eval_variable(goroutine_id, 0, expr)
            v = result.get("Variable") or {}
            print(f"│  {expr:<26} = {flat_value(v)}")
        except Exception as e:
            print(f"│  {expr}: {e}")

    print("└──────────────────────────────────────────────────────────────")


"""
Print the HTTP response received by the client.
Assumes this is called at an entry breakpoint on net/http.redirectBehavior,
which takes resp *Response as an explicit argument. Finds it by type so
the code is independent of the argument's exact parameter name.
"""
def print_http_response_recvd(client: DelveClient, goroutine_id: int) -> None:
    print("\n┌─ HTTP Response (received) ───────────────────────────────────")

    all_vars = get_all_frame_vars(client, goroutine_id, 0)
    resp_var = next(
        (v for v in all_vars if v.get("type") in ("*net/http.Response", "net/http.Response")),
        None,
    )
    if resp_var is None:
        print("│  (no *http.Response variable found in frame 0)")
        print("└──────────────────────────────────────────────────────────────")
        return

    vname = resp_var.get("name", "")
    for field in ["Status", "StatusCode", "Proto", "Header"]:
        try:
            result = client.eval_variable(goroutine_id, 0, f"{vname}.{field}")
            v = result.get("Variable") or {}
            print(f"│  resp.{field:<21} = {flat_value(v)}")
        except Exception as e:
            print(f"│  resp.{field:<21}: {e}")

    print("└──────────────────────────────────────────────────────────────")


def collect_http_request_recvd(client: DelveClient, goroutine_id: int) -> dict:
    exprs = ["req.Method", "req.URL.Path", "req.URL.RawQuery",
             "req.Header", "req.RemoteAddr", "req.Proto"]
    return {expr: _eval_flat(client, goroutine_id, 0, expr) for expr in exprs}


def collect_http_request_sent(client: DelveClient, goroutine_id: int) -> dict:
    exprs = ["req.Method", "req.URL.Scheme", "req.URL.Host",
             "req.URL.Path", "req.URL.RawQuery", "req.Header"]
    return {expr: _eval_flat(client, goroutine_id, 0, expr) for expr in exprs}


def collect_http_response_sent(client: DelveClient, goroutine_id: int) -> dict:
    exprs = ["code", "w.handlerHeader", "w.req.Method",
             "w.req.URL.Path", "w.req.URL.RawQuery"]
    return {expr: _eval_flat(client, goroutine_id, 0, expr) for expr in exprs}


def collect_http_response_recvd(client: DelveClient, goroutine_id: int) -> dict:
    all_vars = get_all_frame_vars(client, goroutine_id, 0)
    resp_var = next(
        (v for v in all_vars if v.get("type") in ("*net/http.Response", "net/http.Response")),
        None,
    )
    if resp_var is None:
        return {}
    vname = resp_var.get("name", "")
    return {
        f"resp.{field}": _eval_flat(client, goroutine_id, 0, f"{vname}.{field}")
        for field in ["Status", "StatusCode", "Proto", "Header"]
    }
