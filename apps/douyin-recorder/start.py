import sys
import os

# Add the script's directory to Python path
script_dir = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, script_dir)

# Now import and run main
from main import *

if __name__ == '__main__':
    # The main.py already has its own __main__ block
    pass
