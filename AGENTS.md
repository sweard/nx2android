# nx2android development rules

- Before modifying code or adding a feature, read [the development guide](docs/DEVELOPMENT_GUIDE.md) and follow the applicable build, test, documentation and contribution instructions. Also follow any nearer `AGENTS.md`.
- Reuse the normal porter and Android runtime entry points. Read [the architecture](docs/ARCHITECTURE.md) when changing their behavior. Update the relevant guide when command-line options, defaults or player workflows change.
- Keep title- and build-specific data in their profiles or existing adapters. Use shared runtime capabilities for behavior that can apply to more than one game, and check the architecture rules before publishing core changes.
- Run the relevant repository tests and build affected Android variants. For a runtime behavior change, record any physical-device validation with the device, driver, game, build and scene. Report the scope of unrun checks separately from completed results. Follow the guide's device-evidence requirements before opening a pull request.
- After each physical-device test, collect the evidence and let any save or checkpoint write finish. When the tested app is no longer in use, stop its package on the device and verify that its process has exited.
- For runtime checkpoints, follow [the onboarding guide](docs/CHECKPOINT_ONBOARDING.md). Keep capture, cold restore, and in-game save after restore as distinct verification steps. Preserve existing save and checkpoint data in test runs.
