"""
Printing and formatting helpers for HTTP messages.
"""

from delve_client_rpc import *

# TODO change to JSON, reformat, take out unneeded info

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
Assumes this is called at a return breakpoint on readResponse and
`resp *http.Response` is in frame 0.
"""
def print_http_response_recvd(client: DelveClient, goroutine_id: int) -> None:
    print("\n┌─ HTTP Response (received) ───────────────────────────────────")

    for expr in ["resp.Status", "resp.StatusCode", "resp.Proto", "resp.Header"]:
        try:
            result = client.eval_variable(goroutine_id, 0, expr)
            v = result.get("Variable") or {}
            print(f"│  {expr:<26} = {flat_value(v)}")
        except Exception as e:
            print(f"│  {expr}: {e}")

    print("└──────────────────────────────────────────────────────────────")

