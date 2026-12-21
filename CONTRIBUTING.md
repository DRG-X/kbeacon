# Contributing to RosLens

Install Python 3.12, uv, Node.js 24, Make and Git. Start a topic branch from main. In GitHub email settings, enable email privacy and copy your GitHub noreply address. Set it locally with `git config user.email YOUR_GITHUB_NOREPLY_ADDRESS`.

```sh
make setup
uv run --locked pre-commit install
make test
```

Run `make contracts` after changing a model. Commit the generated schemas and client together. For ROS changes, run `make integration ROS_DISTRO=jazzy` in an isolated Docker environment. For new rules, include positive and healthy controls, a fixture and a rule page. For dashboard changes, include keyboard and accessibility checks and a capture with synthetic data.

Use small Conventional Commits such as `fix(observer): preserve sample timing`. Explain the issue, testing and remaining limits in your pull request. Follow the [code of conduct](CODE_OF_CONDUCT.md). Use [private disclosure](SECURITY.md) for security reports. Keep keys, personal addresses, real robot data and identifiable screenshots out of Git.

Contribute only material you have the right to submit. Review the [Apache-2.0 license](LICENSE) and sign the contributor license agreement through CLA Assistant when prompted on your first pull request. A successful CLA check is required before merge. Include dependency licenses, source links and notices in the [inventory](docs/THIRD_PARTY.md).
