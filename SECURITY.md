# Security reports

Before the first release, report issues against the latest main revision. During beta, security fixes target the latest 0.1.x patch. Earlier snapshots and downstream modifications have no separate maintenance branch.

Use **Security → Report a vulnerability** on the project repository to open a confidential GitHub security advisory with the maintainers. The private reporting address is the repository URL followed by `/security/advisories/new`. If reporting is unavailable, wait for a verified private channel. Keep vulnerabilities out of public issues, chat and pull requests.

Include the version, platform, affected boundary, impact and a minimal reproduction using synthetic data. Remove credentials, identifiers, proprietary code, bag files and network details. We aim to acknowledge a report within 48 hours and provide an initial assessment within seven days. Coordinate disclosure with the maintainers.

Review the [threat model](docs/THREAT_MODEL.md) and [privacy controls](docs/PRIVACY.md). KBeacon is a development and diagnostics tool. It is not a safety-critical monitor and never actuates the robot.
