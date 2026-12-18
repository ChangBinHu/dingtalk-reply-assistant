"""PyInstaller entry point, containing no machine-specific configuration."""
from assistant_app.__main__ import main

if __name__ == '__main__':
    import sys
    if sys.argv[1:]==['--probe-keychain-component']:
        from assistant_app.browser_auth import _keychain
        if not _keychain('probe',None,service=b'local.dingcode.floating.Playwright'):
            raise SystemExit(1)
    elif sys.argv[1:2]==['--readonly-mcp']:
        from assistant_app.readonly_mcp import serve
        serve(*sys.argv[2:])
    else:
        main()
