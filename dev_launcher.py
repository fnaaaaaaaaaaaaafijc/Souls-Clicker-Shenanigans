"""Separate Dev entry point. Production builds start at main.py and omit this module."""
from developer_tools import DeveloperPublisherDialog
from main import main


if __name__ == "__main__":
    main(dev_mode=True, developer_dialog_class=DeveloperPublisherDialog)
