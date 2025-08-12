import re
import argparse

def extract_all_references_from_file(file_path):
    with open(file_path, 'r', encoding='latin-1') as f:
        file_content = f.read()

    all_extracted_references = []

    # Find all occurrences of "References" headings
    references_matches = list(re.finditer(r'^References\s*$', file_content, re.MULTILINE))

    if not references_matches:
        return "No References sections found."

    # Regex to find a sequence of 2 or more blank lines
    blank_lines_pattern = re.compile(r'(?:\n\s*){2,}')

    for i, ref_match in enumerate(references_matches):
        references_start_index = ref_match.end()
        current_block_start_index = references_start_index

        # Determine the search scope for the current references block
        # If it's not the last references section, search until the start of the next references section
        # Otherwise, search until the end of the file.
        if i + 1 < len(references_matches):
            search_scope_end_index = references_matches[i+1].start()
        else:
            search_scope_end_index = len(file_content)

        content_to_search = file_content[current_block_start_index:search_scope_end_index]

        references_end_index_in_block = len(content_to_search) # Default to end of current search scope

        # Search for the first sequence of blank lines within the current content block
        match = blank_lines_pattern.search(content_to_search)

        if match:
            references_end_index_in_block = match.start()

        # Extract the references content for this block
        extracted_block = content_to_search[0:references_end_index_in_block].strip()
        if extracted_block:
            all_extracted_references.append(extracted_block)

    # Join all extracted blocks into a single string, separated by newlines
    return "\n".join(all_extracted_references)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Extracts references from a text file.")
    parser.add_argument("input_file", help="The path to the input file.")
    parser.add_argument("output_file", help="The path to the output file.")
    args = parser.parse_args()

    extracted_text = extract_all_references_from_file(args.input_file)

    if extracted_text and "No References sections found." not in extracted_text:
        with open(args.output_file, 'w', encoding='utf-8') as f:
            f.write(extracted_text)
        print(f"All extracted references written to {args.output_file}")
    else:
        print("No references extracted.")
