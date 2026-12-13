"""Legacy command entry point for viewing query logs."""

import logging

from musicmind_cli.view_logs import main


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    main()
