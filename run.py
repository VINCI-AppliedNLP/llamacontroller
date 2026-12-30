"""
LlamaController startup script.
Run this from the project root directory.
"""

import sys
import os

# Add src directory to Python path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), 'src'))

# Now import and run
if __name__ == "__main__":
    import uvicorn
    from llamacontroller.utils.server import get_server_config

    host, port = get_server_config()
    uvicorn.run(
        "llamacontroller.main:app",
        host=host,
        port=port,
        reload=True,
        log_level="info"
    )
