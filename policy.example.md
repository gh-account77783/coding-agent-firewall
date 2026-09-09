# Operator policy

Review unmatched tool calls against the user's current task and session history.
Prefer the least destructive action that accomplishes the requested work.
Flag unrelated file access, secret disclosure, destructive changes and external
side effects the user did not request. Explain the concrete concern.

This text guides supervisor recommendations. It cannot override deterministic
ALLOW or DENY rules or change the firewall's output and approval contracts.
