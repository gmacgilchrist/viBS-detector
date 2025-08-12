import argparse
import json
import re
import requests
import unicodedata

def normalize_string(s):
    """Normalizes a string by converting to lowercase, removing diacritics, and non-alphanumeric characters."""
    if not isinstance(s, str):
        return ""
    # Normalize to NFD (Canonical Decomposition) and remove combining characters
    s = ''.join(c for c in unicodedata.normalize('NFD', s) if unicodedata.category(c) != 'Mn')
    # Encode to ASCII and decode back to remove non-ASCII characters (like umlauts)
    s = s.encode('ascii', 'ignore').decode('utf-8')
    # Convert to lowercase and remove non-alphanumeric characters (keep spaces for now)
    s = re.sub(r'[^a-z0-9\s]', '', s.lower())
    return s

def parse_citations(input_file, output_file):
    parsed_references = []
    references_without_doi = []

    with open(input_file, 'r', encoding='utf-8') as f:
        for line in f:
            full_reference = line.strip()
            if not full_reference:
                continue

            doi = extract_doi(full_reference)
            metadata = None
            found_doi_and_validated = False

            if doi:
                metadata = query_crossref_api(doi, full_reference)
                if metadata:
                    found_doi_and_validated = True

            if not found_doi_and_validated:
                print(f"Attempting full-text search for: {full_reference[:50]}...")
                found_doi = search_doi_via_full_text(full_reference)
                if found_doi:
                    # If full-text search found a DOI, query its metadata to store it
                    # No need for retries here, validation already done in search_doi_via_full_text
                    metadata = query_crossref_api(found_doi, full_reference, retries=1)
                    if metadata:
                        doi = found_doi # Assign the found DOI
                        found_doi_and_validated = True

            parsed_references.append({
                'full_reference': full_reference,
                'extracted_doi': doi,
                'metadata': metadata
            })

            if not found_doi_and_validated:
                references_without_doi.append(full_reference)

    with open(output_file, 'w', encoding='utf-8') as f:
        json.dump(parsed_references, f, indent=4)

    if references_without_doi:
        print("\n--- References without a validated DOI after all attempts ---")
        for ref in references_without_doi:
            print(f"- {ref}")
        print("------------------------------------------------------------")
    else:
        print("\nAll references successfully processed with a validated DOI.")

def extract_doi(reference_string):
    # Regex to find common DOI patterns
    # This pattern looks for 'doi:' followed by the DOI, or just the DOI itself
    # It's designed to be broad but might need refinement based on actual data
    doi_match = re.search(r'(?:doi:)?\s*(10.\d{4,9}/[-._;()/:a-zA-Z0-9]+)', reference_string, re.IGNORECASE)
    if doi_match:
        return doi_match.group(1).strip()
    return None

def query_crossref_api(doi, full_reference, retries=3):
    base_url = "https://api.crossref.org/v1/works/"
    current_doi = doi

    for i in range(retries):
        try:
            url = base_url + current_doi
            print(f"Attempting to query CrossRef for DOI: {current_doi} (Attempt {i+1}/{retries})")
            response = requests.get(url, timeout=10) # Using requests for direct API call
            response.raise_for_status()  # Raise an exception for HTTP errors
            data = response.json()

            if data and data.get('status') == 'ok' and 'message' in data:
                metadata = data['message']
                if validate_metadata(metadata, full_reference):
                    print(f"Successfully retrieved and validated metadata for DOI: {current_doi}")
                    return metadata
                else:
                    print(f"Metadata validation failed for DOI: {current_doi}. Retrying with truncated DOI if possible.")
            else:
                print(f"CrossRef API returned an unexpected status or no message for DOI: {current_doi}. Retrying with truncated DOI if possible.")

        except requests.exceptions.RequestException as e:
            print(f"Request failed for DOI {current_doi}: {e}")

        # If validation fails or request fails, try truncating the DOI
        if '/' in current_doi:
            current_doi = current_doi.rsplit('/', 1)[0] # Remove content after last slash
            print(f"Truncating DOI to: {current_doi}")
        else:
            print(f"Cannot truncate DOI further: {current_doi}. Aborting retries.")
            break # No more slashes to truncate

    print(f"Failed to retrieve valid metadata for DOI: {doi} after {retries} attempts.")
    return None

def search_doi_via_full_text(full_reference, retries=1):
    search_url = "https://api.crossref.org/v1/works"
    params = {"query.bibliographic": full_reference, "rows": 1}

    for i in range(retries):
        try:
            print(f"Attempting full-text search for reference: '{full_reference[:50]}...' (Attempt {i+1}/{retries})")
            response = requests.get(search_url, params=params, timeout=10)
            response.raise_for_status()
            data = response.json()

            if data and data.get('status') == 'ok' and 'message' in data and 'items' in data['message'] and data['message']['items']:
                item = data['message']['items'][0] # Take the first result
                found_doi = item.get('DOI')
                if found_doi:
                    print(f"Found potential DOI via full-text search: {found_doi}")
                    # Validate this found DOI against the original reference
                    if validate_metadata(item, full_reference):
                        print(f"Validated DOI from full-text search: {found_doi}")
                        return found_doi
                    else:
                        print(f"Validation failed for DOI {found_doi} from full-text search.")
                else:
                    print("No DOI found in full-text search result.")
            else:
                print("Full-text search returned no relevant items.")

        except requests.exceptions.RequestException as e:
            print(f"Full-text search request failed: {e}")
        except Exception as e:
            print(f"An unexpected error occurred during full-text search: {e}")

    print(f"Full-text search failed to find a valid DOI for reference: '{full_reference[:50]}...' ")
    return None

def validate_metadata(metadata, full_reference):
    # Check year
    published_year = None
    if 'published-print' in metadata and 'date-parts' in metadata['published-print'] and metadata['published-print']['date-parts']:
        published_year = str(metadata['published-print']['date-parts'][0][0])
    elif 'published-online' in metadata and 'date-parts' in metadata['published-online'] and metadata['published-online']['date-parts']:
        published_year = str(metadata['published-online']['date-parts'][0][0])

    year_in_reference = re.search(r'\b(19|20)\d{2}\b', full_reference)

    year_match = False
    if published_year and year_in_reference:
        if published_year == year_in_reference.group(0):
            year_match = True
        else:
            print(f"Year mismatch: API year {published_year}, Reference year {year_in_reference.group(0)}")
    elif published_year and not year_in_reference:
        print(f"API returned year {published_year} but no year found in reference.")
    elif not published_year and year_in_reference:
        print(f"Reference has year {year_in_reference.group(0)} but no year found in API metadata.")
    else:
        print("No year found in either API metadata or reference.")

    # Check first author's last name
    author_match = False
    if 'author' in metadata and metadata['author']:
        first_author_surname = metadata['author'][0].get('family')
        if first_author_surname:
            normalized_api_surname = normalize_string(first_author_surname)
            normalized_full_reference = normalize_string(full_reference)

            if normalized_api_surname and normalized_api_surname in normalized_full_reference:
                author_match = True
            else:
                print(f"Author mismatch: Normalized API author surname '{normalized_api_surname}' not found in normalized reference.")
        else:
            print("First author surname not found in API metadata.")
    else:
        print("No author information in API metadata.")

    return year_match and author_match

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description='Parse full citations from a text file and fetch metadata.')
    parser.add_argument('input_file', type=str, help='The path to the input text file with one reference per line.')
    parser.add_argument('output_file', type=str, help='The path to the output JSON file.')
    args = parser.parse_args()

    parse_citations(args.input_file, args.output_file)