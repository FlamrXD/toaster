from libs.gdrive.auth import get_drive_service
from libs.gdrive.items import search
from libs.gdrive.items import download
from libs.gdrive.items import list_items
import argparse
import configparser
config = configparser.ConfigParser()
config.read('config.ini')

def main():

    parser = argparse.ArgumentParser()
    parser.add_argument("-l", "--list", action="store_true", help="Lists items in the folder")
    parser.add_argument("-d", "--download", type=str, metavar="ID", help="Download item from id (get the id from -l)")
    args = parser.parse_args()
    if args.list:
        list_items()
    if args.download:
        folder_id = config['GoogleDrive']['folder_id']
        item_id = args.download
        download(item_id, folder_id)
if __name__ == "__main__":
    main()