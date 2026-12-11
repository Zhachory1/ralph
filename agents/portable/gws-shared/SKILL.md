---
name: gws-shared
description: Keep Google Workspace CLI calls within the assigned account and provider scope.
---

Use the operator-approved private profile for this channel. Verify account
and source identity before accessing data, and follow the role's credential
override and working-directory checks. Never borrow credentials from another
profile or include them in logs. Provider permission is not consent to send.
When clearing credential overrides, keep HOME, USER and LOGNAME set and never use `env -i`: gws derives its credential key from them and deletes a profile it cannot decrypt.
Stop when identity, scope, or the outcome of a write is uncertain.
