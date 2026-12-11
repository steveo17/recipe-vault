import io
import json
import os
import time
from typing import List, Literal
from docx import Document
from google import genai
from google.genai import types
from google.oauth2 import service_account
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseDownload
from openpyxl import load_workbook
from pydantic import BaseModel
from pypdf import PdfReader


class RecipeSchema(BaseModel):
    title: str
    category: Literal[
        "Pizza",
        "Bread",
        "Desserts",
        "Breakfast",
        "Appetizers",
        "Sides",
        "Entrees",
        "Sauces & Seasoning",
    ]
    prep_time: str
    cook_time: str
    ingredients: List[str]
    instructions: List[str]
    tags: List[str]
    raw_ocr_text: str
    source_publication: str
    source_url: str


def get_drive_service():
    creds_json = json.loads(os.environ["GDRIVE_CREDENTIALS"])
    creds = service_account.Credentials.from_service_account_info(
        creds_json, scopes=["https://www.googleapis.com/auth/drive.readonly"]
    )
    return build("drive", "v3", credentials=creds)


def download_bytes(drive, file_id: str) -> bytes:
    request = drive.files().get_media(fileId=file_id)
    fh = io.BytesIO()
    downloader = MediaIoBaseDownload(fh, request)
    done = False
    while not done:
        _, done = downloader.next_chunk()
    return fh.getvalue()


def extract_docx_text(raw_bytes: bytes) -> str:
    doc = Document(io.BytesIO(raw_bytes))
    parts = [p.text.strip() for p in doc.paragraphs if p.text and p.text.strip()]
    for table in doc.tables:
        for row in table.rows:
            cells = [c.text.strip() for c in row.cells if c.text and c.text.strip()]
            if cells:
                parts.append(" | ".join(cells))
    return "\n".join(parts)


def extract_xlsx_text(raw_bytes: bytes) -> str:
    wb = load_workbook(io.BytesIO(raw_bytes), data_only=True)
    sections = []
    for sheet_name in wb.sheetnames:
        ws = wb[sheet_name]
        rows_out = []
        for row in ws.iter_rows(values_only=True):
            vals = [str(v).strip() for v in row if v is not None and str(v).strip()]
            if vals:
                rows_out.append(" | ".join(vals))
        if rows_out:
            sections.append(f"[Sheet: {sheet_name}]\n" + "\n".join(rows_out))
    return "\n\n".join(sections)


def parse_with_gemini(client: genai.Client, content_parts: list, max_retries: int = 5) -> dict:
    prompt = (
        "Extract the recipe from this input into structured JSON. "
        "Preserve exact measurements, weights, baker's percentages, and notes. "
        "If the recipe comes from a known publication, blog, or cooking site (such as NYT Cooking, Skinnytaste, Serious Eats, Food Network, Ambitious Kitchen), set source_publication to its clean name (otherwise empty string), and set source_url if a full recipe URL appears in the text or header. "
        "Include the full unedited transcription in raw_ocr_text."
    )
    for attempt in range(max_retries):
        try:
            response = client.models.generate_content(
                model="gemini-3.5-flash-lite",
                contents=[prompt, *content_parts],
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    response_schema=RecipeSchema,
                    temperature=0.1,
                ),
            )
            return json.loads(response.text)
        except Exception as e:
            msg = str(e)
            is_retryable = "429" in msg or "RESOURCE_EXHAUSTED" in msg or "503" in msg or "UNAVAILABLE" in msg
            if not is_retryable or attempt == max_retries - 1:
                raise
            wait_s = 25 if ("429" in msg or "RESOURCE_EXHAUSTED" in msg) else 5 * (attempt + 1)
            print(f"Rate limit or temporary error (attempt {attempt + 1}/{max_retries}); waiting {wait_s}s...")
            time.sleep(wait_s)


def save_recipes(output_path: str, recipes: list) -> None:
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(recipes, f, indent=2)


def sync() -> None:
    drive = get_drive_service()
    api_key = os.environ["GEMINI_API_KEY"].strip()
    ai_client = genai.Client(api_key=api_key)
    folder_id = os.environ["GDRIVE_FOLDER_ID"].strip()

    os.makedirs("data", exist_ok=True)
    output_path = "data/recipes.json"

    existing = {}
    if os.path.exists(output_path):
        with open(output_path, "r", encoding="utf-8") as f:
            for item in json.load(f):
                existing[item["id"]] = item

    query = f"'{folder_id}' in parents and trashed = false"
    results = drive.files().list(
        q=query,
        pageSize=200,
        fields="files(id, name, mimeType, modifiedTime, webViewLink)",
    ).execute()
    files = results.get("files", [])
    print(f"Found {len(files)} files in Drive folder.")

    updated_recipes = []

    for file in files:
        fid = file["id"]
        mime = file["mimeType"]
        mod_time = file["modifiedTime"]

        if fid in existing and existing[fid].get("modifiedTime") == mod_time:
            updated_recipes.append(existing[fid])
            continue

        print(f"Processing: {file['name']} ({mime})")

        try:
            if mime == "application/vnd.google-apps.document":
                raw_bytes = drive.files().export(fileId=fid, mimeType="text/plain").execute()
                text_content = raw_bytes.decode("utf-8")
                parsed = parse_with_gemini(ai_client, [text_content])
                source_label = "Google Doc"

            elif mime == "application/vnd.openxmlformats-officedocument.wordprocessingml.document":
                docx_bytes = download_bytes(drive, fid)
                text_content = extract_docx_text(docx_bytes)
                parsed = parse_with_gemini(ai_client, [text_content])
                source_label = "Google Doc"

            elif mime == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet":
                xlsx_bytes = download_bytes(drive, fid)
                text_content = extract_xlsx_text(xlsx_bytes)
                if not text_content.strip():
                    print(f"Skipping empty spreadsheet: {file['name']}")
                    continue
                parsed = parse_with_gemini(ai_client, [text_content])
                source_label = "Google Doc"

            elif mime == "application/pdf":
                pdf_bytes = download_bytes(drive, fid)
                reader = PdfReader(io.BytesIO(pdf_bytes))
                text_content = "\n".join(page.extract_text() or "" for page in reader.pages)
                parsed = parse_with_gemini(ai_client, [text_content])
                source_label = "PDF"

            elif mime.startswith("image/"):
                img_bytes = download_bytes(drive, fid)
                image_part = types.Part.from_bytes(data=img_bytes, mime_type=mime)
                parsed = parse_with_gemini(ai_client, [image_part])
                source_label = "Handwritten"

            else:
                print(f"Skipping unsupported file type: {file['name']}")
                continue

            parsed["sourcePublication"] = parsed.pop("source_publication", "").strip()
            parsed["sourceUrl"] = parsed.pop("source_url", "").strip()
            parsed.update({
                "id": fid,
                "fileName": file["name"],
                "sourceType": source_label,
                "modifiedTime": mod_time,
                "driveUrl": file.get("webViewLink", ""),
            })
            updated_recipes.append(parsed)
            save_recipes(output_path, updated_recipes)
            time.sleep(3.5)
        except Exception as e:
            print(f"Error processing {file['name']}: {e}")

    save_recipes(output_path, updated_recipes)
    print(f"Total recipes saved: {len(updated_recipes)}")


if __name__ == "__main__":
    sync()
