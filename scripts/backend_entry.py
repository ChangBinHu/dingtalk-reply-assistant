"""PyInstaller entry point, containing no machine-specific configuration."""
from assistant_app.__main__ import main

if __name__ == '__main__':
    import sys
    if sys.argv[1:2]==['--readonly-mcp']:
        from assistant_app.readonly_mcp import serve
        serve(*sys.argv[2:])
    else:
        main()
