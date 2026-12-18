"""Attach verifiable source excerpts without inventing policy facts."""
import json
import re

def excerpts(answer,documents,tool_results,max_chars=2400):
    cited={(match.group(1),int(match.group(2))) for match in re.finditer(
        r'\[(?:document_id\s+)?([\w-]+)\s+v(\d+)\]',answer)}
    # Distinctive identifiers from actual tool results can ground explanations
    # such as a ticket priority. Ordinary words do not trigger extra citations.
    markers=set(re.findall(r'\b[A-Z][A-Z0-9_-]*\d[A-Z0-9_-]*\b',json.dumps(tool_results,ensure_ascii=False)))
    markers={value for value in markers if re.search(r'(?<!\w)'+re.escape(value)+r'(?!\w)',answer)}
    selected=[]
    seen=set()
    used=0
    for doc in documents:
        key=(doc['document_id'],doc['version'])
        if key in seen:
            continue
        reason='cited' if key in cited else 'tool_value' if any(
            re.search(r'(?<!\w)'+re.escape(value)+r'(?!\w)',doc['text']) for value in markers) else None
        if not reason:
            continue
        block=f'\n\nУсловия из [{key[0]} v{key[1]}]:\n> '+doc['text'].replace('\n','\n> ')
        if used+len(block)>max_chars:
            continue
        selected.append({'document_id':key[0],'version':key[1],'reason':reason,'text':block})
        seen.add(key)
        used+=len(block)
    return selected
