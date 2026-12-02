# Runtime setup

Use [MULTICA.md](MULTICA.md) to start the pinned native-Multica stack in
[multica.yaml](multica.yaml), initialize private secrets, and connect OpenCode.

The Paperclip database Compose file and enrollment examples have been removed
from this branch. No command here removes or changes the installed Paperclip
database or credentials. The user separately requested shutdown of the installed
Paperclip server/database and its dedicated HTTPS route; stored data remains.

Historical Hermes instructions are retained in
[the reference guide](../docs/history/hermes-compose.md), not as a supported
installation path.
