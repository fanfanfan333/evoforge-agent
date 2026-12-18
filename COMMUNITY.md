# EvoForge Agent Community

EvoForge Agent is built in the open. There are several ways to connect with
maintainers and other operators.

## Where to ask which question

| Question type | Channel |
|---------------|---------|
| Reproducible bug, help or feature request | [Open an issue](https://github.com/fanfanfan333/evoforge-agent/issues/new) |
| Project feedback or architecture question | [Search existing issues](https://github.com/fanfanfan333/evoforge-agent/issues) |
| Security vulnerability | [Private reporting instructions](SECURITY.md) |

## Contributing code

See [CONTRIBUTING.md](CONTRIBUTING.md) for PR workflow, code style, and
test requirements. New connectors, workflow templates, and integration
fixes are especially welcome — pick anything in
[ROADMAP.md](ROADMAP.md) flagged "pending" and open an issue first to
discuss approach.

## Code of conduct

This project follows the [Contributor Covenant 2.1](CODE_OF_CONDUCT.md).
Be kind. Disagreement is fine; disrespect is not.

## Maintainers

This repository is maintained by [@fanfanfan333](https://github.com/fanfanfan333).
The original ForgeFlow project is credited to [Joel Johnson Thomas](https://github.com/JoelJohnsonThomas/forgeflow).

## Anonymous adoption telemetry

EvoForge Agent ships an opt-in telemetry emitter
([forgeflow/telemetry/](forgeflow/telemetry/)). It is OFF by default.
When enabled, it sends a small set of non-PII fields (event_name,
workflow_type, version, error_class) to a webhook the operator
configures — see [`.env.example`](.env.example) for the variables.

The community itself doesn't run a telemetry endpoint. The plumbing is
there for operators who want to instrument their own deployments.
