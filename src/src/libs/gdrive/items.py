from .auth import get_drive_service
import io
import os
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
import configparser
from googleapiclient.http import MediaIoBaseDownload
config = configparser.ConfigParser()
config.read('config.ini')
def list_items():
    folder_name = "Toaster"
    service = get_drive_service()
    escaped_name = folder_name.replace("'", "\\'")
    find_query = (
        f"name = '{escaped_name}' "
        "and mimeType = 'application/vnd.google-apps.folder' "
        "and trashed = false"
    )

    results = (
        service.files()
        .list(q=find_query, fields="files(id, name)")
        .execute()
    )
    folders = results.get("files", [])

    if not folders:
        folder_meta = {
            "name": folder_name,
            "mimeType": "application/vnd.google-apps.folder",
        }
        created = (
            service.files()
            .create(body=folder_meta, fields="id")
            .execute()
        )
        folder_id = created["id"]
        print(f"Created folder '{folder_name}' (ID: {folder_id}).")
        config['GoogleDrive']['folder_id'] = folder_id
        with open('config.ini', 'w') as configfile:
            config.write(configfile)
    else:
        folder_id = folders[0]["id"]
        if len(folders) > 1:
            print(
                f"Note: Found {len(folders)} folders named '{folder_name}'. "
                f"Listing contents of the first one (ID: {folder_id})."
            )
        config['GoogleDrive']['folder_id'] = folder_id
        with open('config.ini', 'w') as configfile:
            config.write(configfile)
    search(folder_id)
def search(id):
    service = get_drive_service()
    list_query = f"'{id}' in parents and trashed = false"
    page_token = None
    found_any = False
    folder_info = (
        service.files()
        .get(fileId=id, fields="id, name")
        .execute()
    )
    folder_name = folder_info["name"]
    print(f"\nItems in '{folder_name} ({id})':")

    while True:
        response = (
            service.files()
            .list(
                q=list_query,
                fields="nextPageToken, files(id, name, mimeType)",
                pageSize=100,
                pageToken=page_token,
            )
            .execute()
        )

        files = response.get("files", [])
        print(files)
        if files:
            found_any = True
            for file in files:
                kind = (
                    "Folder"
                    if file.get("mimeType") == "application/vnd.google-apps.folder"
                    else "File"
                )
                print(f"[{kind}] {file['name']} (ID: {file['id']})")

        page_token = response.get("nextPageToken")
        if not page_token:
            break

    if not found_any:
        print("(This folder is empty)")
def download(itemid, folderid):
    service = get_drive_service()
    file_meta = service.files().get(
        fileId=itemid,
        fields="name, mimeType, parents"
    ).execute()

    parents = file_meta.get("parents", [])
    if folderid not in parents:
        raise ValueError(f"Item '{itemid}' is not inside folder '{folderid}'.")

    folder_meta = service.files().get(fileId=folderid, fields="name").execute()
    local_dir = folder_meta["name"]
    os.makedirs(local_dir, exist_ok=True)

    file_name = file_meta["name"]
    mime_type = file_meta["mimeType"]

    if mime_type == "application/vnd.google-apps.document":
        request = service.files().export_media(fileId=itemid, mimeType="application/pdf")
        file_name += ".pdf"
    elif mime_type == "application/vnd.google-apps.spreadsheet":
        request = service.files().export_media(fileId=itemid, mimeType="text/csv")
        file_name += ".csv"
    elif mime_type == "application/vnd.google-apps.presentation":
        request = service.files().export_media(fileId=itemid, mimeType="application/pdf")
        file_name += ".pdf"
    else:
        request = service.files().get_media(fileId=itemid)

    output_path = os.path.join(local_dir, file_name)

    with io.FileIO(output_path, "wb") as fh:
        downloader = MediaIoBaseDownload(fh, request)
        done = False
        while not done:
            status, done = downloader.next_chunk()
            if status:
                print(f"Downloading {file_name}: {int(status.progress() * 100)}%")

    print(f"Saved to: {output_path}")
    return output_path
