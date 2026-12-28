# Security

Please report a vulnerability through GitHub's private vulnerability reporting on this
repository (Security tab, "Report a vulnerability"), not in a public issue.

In scope: any way to make this server change data, run more than one statement, read a
table its role isn't granted, call a blocked function, run past its limits, or leak the
connection string.

Releases are signed with Sigstore-backed GitHub attestations. Verify a download with
`gh attestation verify <file> --repo jfaturoti/postgres-readonly-mcp`.
