from app.evidence import excerpts

def test_excerpts_preserve_changed_conditions_and_source_version():
    doc={'document_id':'retention-policy','version':7,
         'text':'Срок — 45 дней. Окончательная очистка отменяет восстановление.'}
    result=excerpts('Срок 45 дней [retention-policy v7].',[doc],[])
    assert len(result)==1
    assert 'Окончательная очистка отменяет восстановление' in result[0]['text']
    assert '[retention-policy v7]' in result[0]['text']
    assert not excerpts('Срок [retention-policy v6].',[doc],[])

def test_only_actual_citations_or_tool_values_select_evidence():
    doc={'document_id':'priority-policy','version':1,'text':'P1 означает полную недоступность.'}
    assert not excerpts('Приоритет P1.',[doc],[])
    result=excerpts('Приоритет P1.',[doc],[{'priority':'P1'}])
    assert len(result)==1 and result[0]['reason']=='tool_value'
    assert not excerpts('Приоритет P10.',[doc],[{'priority':'P10'}])

def test_excerpts_have_a_budget_and_do_not_add_unrelated_sources():
    docs=[{'document_id':'relevant','version':1,'text':'Нужное условие.'},
          {'document_id':'unrelated','version':1,'text':'Постороннее правило.'}]
    assert not excerpts('[relevant v1]',docs,[],max_chars=5)
    result=excerpts('[relevant v1]',docs,[])
    assert len(result)==1 and result[0]['document_id']=='relevant'
