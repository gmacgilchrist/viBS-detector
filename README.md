# viBS-detector

This repository contains scripts for extracting and parsing references from scientific documents.

## Setup

1.  **Clone the repository:**
    ```bash
    git clone https://github.com/your-username/viBS-detector.git
    cd viBS-detector
    ```

2.  **Install dependencies (using `uv`):**
    ```bash
    uv sync
    ```

## Usage

### Extracting References

The `extract_references.py` script can be used to extract the "References" section from a text file. It takes two command-line arguments: the input file path and the output file path.

**Usage:**

```bash
uv run python extract_references.py <input_file_path> <output_file_path>
```

**Example:**

```bash
uv run python extract_references.py my_document_converted.txt all_extracted_references.txt
```

This will extract the references from `my_document_converted.txt` and save them to `all_extracted_references.txt`.

### Parsing Individual References

The `parse_individual_references.py` script can be used to parse individual references from a text file containing one reference per line.

**Example:**

```bash
uv run python parse_individual_references.py all_extracted_references.txt my_parsed_references.json
```

This will parse each reference in `all_extracted_references.txt` and save the structured data to `my_parsed_references.json`.

### Parsing Citations with Metadata

The `parse_citations.py` script processes a text file containing full references (e.g., output from `extract_references.py`), attempts to extract DOIs, queries the CrossRef API for metadata, validates the metadata, and saves the results to a JSON file.

**Usage:**

```bash
uv run python parse_citations.py <input_references_file> <output_json_file>
```

**Example:**

```bash
uv run python parse_citations.py all_extracted_references.txt parsed_citations_with_metadata.json
```

This will read references from `all_extracted_references.txt`, fetch metadata, and save the structured data to `parsed_citations_with_metadata.json`.

## Todo: 

- [ ] Some DOIs are not parsed or confirmed properly. Investigate examples and refine logic. 
    - Example: 10.1289/ehp.1510037 resolves to https://ehp.niehs.nih.gov/doi/10.1289/ehp.1510037
    - But `Allen, J., Macnaughton, P., Satish, U., et al. (2015). Associations of cognitive function scores with carbon dioxide, ventilation, and volatile organic compound exposures in office workers: A controlled exposure study of green and conventional office environments. Environmental Health Perspectives. 124. https://doi.org/10.1289/ehp.1510037`

    is listed as unvalidated.
    