"""Result presentation (stage 3, T8; design D12): chart choice, text conclusion, number check, template fallback.

This package never touches a database or any execution capability: it only sees the question, the
result columns and rows, and whether the role's data scope is restricted. The conclusion LLM gets a
plain completion request with the result wrapped as data (no tools exist in the client).
"""
