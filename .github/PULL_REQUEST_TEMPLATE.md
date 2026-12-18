## What changed

## Why

## Trust posture checklist

- [ ] No server execution outside opt-in `--probe` with consent.
- [ ] No network calls, telemetry, or new runtime dependencies.
- [ ] No secret values printed, logged, or stored; new output paths
      have a planted-secret test.
- [ ] User-controlled strings escaped for the output format.
- [ ] Tests pass: `PYTHONPATH=src python3 -m unittest discover -s tests`
- [ ] README or docs updated if behavior changed.
