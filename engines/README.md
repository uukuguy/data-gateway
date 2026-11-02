# Model engine environments

The Capstone interchange baseline is pandapower 3.4.0 and PyPSA 1.3.0.
They require pandas 2.x and 3.x respectively, so they must not share an environment.

`make model-engines` installs the main environment (pandapower) and the independent
`engines/pypsa/.venv` environment. Both dependency graphs have lockfiles.
`DATA_GATEWAY_PYPSA_PYTHON` can select a separately provisioned PyPSA interpreter.
The gateway checks the actual package versions and includes them in model cache keys
and artifact manifests. It does not force incompatible dependency overrides.

The internal worker exchanges finite JSON and native files. The service invokes export
and SDK load checks only. Calculation validation is invoked from the test/client scripts;
Capstone owns application power-flow and optimization execution.
