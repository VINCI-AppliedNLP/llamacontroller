# Testing Guide

This directory contains the automated tests for the LlamaController project.

## Test Structure

```
tests/
├── conftest.py              # Pytest configuration and shared fixtures
├── test_config.py           # Configuration management tests
├── test_gpu_detection.py    # GPU detection tests
├── test_api_endpoints.py    # API endpoint integration tests
├── test_lifecycle.py        # Lifecycle management tests
├── test_api.py             # API unit tests
└── mock/                   # Mock data for testing
    ├── nvidia-smi.bat      # Mock GPU detection script
    └── scenarios/          # Different GPU scenarios
```

## Running Tests

### Run all unit tests (no server required)

```bash
pytest tests/ -v -m "not integration"
```

### Run specific test files

```bash
# GPU detection tests
pytest tests/test_gpu_detection.py -v

# Configuration tests
pytest tests/test_config.py -v

# Lifecycle tests
pytest tests/test_lifecycle.py -v
```

### Run integration tests (in-process, no server startup required)

```bash
pytest tests/ -v -m integration
```

### Generate a coverage report

```bash
pytest tests/ --cov=src/llamacontroller --cov-report=html --cov-report=term
```

The coverage report is generated in the `htmlcov/` directory.

## Test Markers

Tests are categorized with the following markers:

- `unit`: Unit tests (fast, no external dependencies)
- `integration`: Integration tests (in-process end-to-end)
- `slow`: Slow-running tests

### Run tests with a specific marker

```bash
# Run only unit tests
pytest -v -m unit

# Skip integration tests
pytest -v -m "not integration"
```

## CI/CD Integration

The project is configured with pytest and integrates easily into CI/CD pipelines:

```bash
# Run in a CI environment
pytest tests/ -v -m "not integration" --tb=short
```

## Mock GPU Testing

Tests use `tests/mock/nvidia-smi.bat` to simulate GPU detection, so no real GPU hardware is needed. This lets the tests run in any environment, including CI/CD pipelines.

Mock data lives in the `tests/mock/scenarios/` directory and covers different GPU state scenarios.

## Writing New Tests

1. Create a new `test_*.py` file in the `tests/` directory
2. Follow the pytest class and method naming conventions:
   - Class name: `TestXxx`
   - Method name: `test_xxx`
3. Add appropriate test markers
4. Use a docstring to describe the test purpose

Example:

```python
import pytest

class TestMyFeature:
    """Test my feature functionality."""
    
    def test_basic_functionality(self):
        """Test that basic functionality works."""
        result = my_function()
        assert result == expected_value
    
    @pytest.mark.integration
    def test_with_server(self):
        """Test that requires running server."""
        response = requests.get("http://localhost:3000/api/test")
        assert response.status_code == 200
```

## Debugging Tests

### Show print output

```bash
pytest tests/ -v -s
```

### Enter the debugger

```bash
pytest tests/ -v --pdb
```

### Enter the debugger on failure

```bash
pytest tests/ -v --pdb --pdbcls=IPython.terminal.debugger:TerminalPdb
```

## FAQ

### Test failure: configuration file not found

Make sure to run the tests from the project root directory:

```bash
cd /path/to/llamacontroller
pytest tests/
```

### Mock GPU detection does not work

Make sure the `tests/mock/nvidia-smi.bat` file exists and is executable.
