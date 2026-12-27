from practice.record_tools import filter_country, sum_units


def test_sum_units_with_records():
    rows = [{"quantity": 3}, {"quantity": 2}]
    assert sum_units(rows) == 5


def test_sum_units_with_empty_list():
    assert sum_units([]) == 0

def test_filter_country_with_no_match():
    rows = [{"country": "UK", "quantity": 3}]
    result = filter_country(rows, "JP")
    assert result == []