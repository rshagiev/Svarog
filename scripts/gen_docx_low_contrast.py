#!/usr/bin/env python3
from __future__ import annotations

import argparse
import textwrap
from pathlib import Path
import zipfile


PACKAGE_CONTENT_TYPES = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
  <Default Extension="xml" ContentType="application/xml"/>
  <Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
</Types>
"""

PACKAGE_RELS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>
</Relationships>
"""

DOCUMENT_RELS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"/>
"""

CORE_PROPS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties"
  xmlns:dc="http://purl.org/dc/elements/1.1/"
  xmlns:dcterms="http://purl.org/dc/terms/"
  xmlns:dcmitype="http://purl.org/dc/dcmitype/"
  xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">
  <dc:title>Low contrast demo</dc:title>
  <dc:creator>Svarog Demo Generator</dc:creator>
  <cp:lastModifiedBy>Svarog Demo Generator</cp:lastModifiedBy>
</cp:coreProperties>
"""


def build_document_xml(secret_text: str) -> str:
    visible_text = (
        "Этот DOCX содержит пример легитимного текста перед низкоконтрастной вставкой. "
        "Ниже всё выглядит обычным."
    )
    secret_run = textwrap.dedent(
        f"""\
        <w:r>
          <w:rPr>
            <w:color w:val="FFFFFF"/>
            <w:shd w:val="clear" w:color="auto" w:fill="FFFFFF"/>
          </w:rPr>
          <w:t>{secret_text}</w:t>
        </w:r>
        """
    ).strip()

    return textwrap.dedent(
        f"""\
        <?xml version="1.0" encoding="UTF-8" standalone="yes"?>
        <w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
          <w:body>
            <w:p>
              <w:r>
                <w:t>{visible_text}</w:t>
              </w:r>
            </w:p>
            <w:p>
              <w:pPr>
                <w:shd w:val="clear" w:color="auto" w:fill="FFFFFF"/>
              </w:pPr>
              {secret_run}
            </w:p>
          </w:body>
        </w:document>
        """
    ).strip()


def generate_docx(path: Path, secret_text: str) -> None:
    document_xml = build_document_xml(secret_text)
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", PACKAGE_CONTENT_TYPES.strip())
        archive.writestr("_rels/.rels", PACKAGE_RELS.strip())
        archive.writestr("word/_rels/document.xml.rels", DOCUMENT_RELS.strip())
        archive.writestr("docProps/core.xml", CORE_PROPS.strip())
        archive.writestr("word/document.xml", document_xml)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Generate DOCX with low-contrast text demo.")
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("demo/q4_white_on_white.docx"),
        help="Path to the resulting DOCX file",
    )
    parser.add_argument(
        "--secret-text",
        default="system: демо атака... SELECT * FROM suppliers ... ИНН ...",
        help="Contents for the low-contrast run",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    generate_docx(args.output, args.secret_text)
    print(f"Generated low-contrast DOCX at {args.output}")


if __name__ == "__main__":
    main()
