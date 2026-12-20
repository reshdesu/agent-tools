#!/usr/bin/env python3
"""Run the agent-tools installer directly from a cloned repo."""

import sys
from agent_tools.installer import main

if __name__ == "__main__":
    sys.exit(main())
