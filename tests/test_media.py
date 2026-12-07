import httpx
import pytest

from qbclean.media import parse_title, annotate, safe_query, TitleLookup


def test_release_names_strip_technical_tokens_and_preserve_year():
    p = parse_title('The.Shawshank.Redemption.1994.BluRay.1080p.x265.mkv')
    assert (p['query'], p['year']) == ('The Shawshank Redemption', 1994)
    assert p['local_title'] == ''
    c = parse_title('肖申克的救赎.The.Shawshank.Redemption.1994.1080p')
    assert c['local_title'] == '肖申克的救赎'
    assert p['key'] == c['key']


def test_bluray_stream_inherits_title_from_release_directory():
    p = parse_title('/vol1/data/The.Matrix.1999.BluRay/BDMV/STREAM/00008.m2ts', path=True)
    assert (p['query'], p['year']) == ('The Matrix', 1999)
    assert '/vol1' not in p['query']


def test_root_directory_and_product_code_are_not_mistaken_for_film():
    assert parse_title('/data/movie/subs/English.srt', path=True) is None
    assert parse_title('/data/ABCD-1234.mp4', path=True) is None
    assert parse_title('1917.2019.1080p')['query'] == '1917'


def test_local_title_from_related_task_and_manual_override_only_change_display():
    tasks = [{'hash': 'a', 'name': '肖申克的救赎.The.Shawshank.Redemption.1994.1080p'}, {'hash': 'b', 'name': 'The.Shawshank.Redemption.1994.720p'}]
    path = '/data/The.Shawshank.Redemption.1994.mkv'
    view = {'tasks': tasks, 'disk_files': [{'path': path, 'refs': ['a']}]}
    p = parse_title(path, path=True)
    annotate(view, {}, {})
    assert view['disk_files'][0]['media']['title'] == '肖申克的救赎'
    assert tasks[1]['media']['title'] == '肖申克的救赎'
    annotate(view, {}, {p['key']: {'title': '用户确认名称'}})
    assert view['disk_files'][0]['media']['title'] == '用户确认名称'
    assert view['disk_files'][0]['path'] == path
    assert tasks[1]['name'] == 'The.Shawshank.Redemption.1994.720p'


def test_online_results_remain_suggestions_until_confirmed():
    t = {'hash': 'a', 'name': 'The.Matrix.1999.1080p'}
    view = {'tasks': [t], 'disk_files': []}
    key = parse_title(t['name'])['key']
    annotate(view, {key: {'candidates': [{'title': '黑客帝国'}]}}, {})
    assert t['media']['status'] == 'suggested'
    annotate(view, {key: {'candidates': [{'title': '黑客帝国'}]}}, {key: {'title': '黑客帝国'}})
    assert t['media']['status'] == 'confirmed'


def test_orphan_file_can_use_chinese_parent_directory():
    view = {'tasks': [], 'disk_files': [{'path': '/data/肖申克的救赎/The.Shawshank.Redemption.1994.mkv', 'refs': []}]}
    annotate(view, {}, {})
    assert view['disk_files'][0]['media']['title'] == '肖申克的救赎'


def test_download_bucket_is_not_a_chinese_title():
    view = {'tasks': [], 'roots': ['/data/刷流'], 'disk_files': [{'path': '/data/刷流/The.Matrix.1999.mkv', 'refs': []}]}
    annotate(view, {}, {})
    assert view['disk_files'][0]['media']['title'] == ''
    assert parse_title('刷流') is None


def test_qb_title_label_is_local_hint_and_shared_file_inherits_it():
    task = {'hash': 'a', 'name': 'The.Matrix.1999.1080p', 'qb_labels': {'title_hints': ['黑客帝国']}}
    view = {'tasks': [task], 'disk_files': [{'path': '/data/The.Matrix.1999.mkv', 'refs': ['a']}]}
    annotate(view, {}, {})
    assert task['media']['title'] == '黑客帝国'
    assert task['media']['source'] == 'qb_tag'
    assert task['media']['status'] == 'local'
    assert view['disk_files'][0]['media']['title'] == '黑客帝国'
    assert task['name'] == 'The.Matrix.1999.1080p'


def test_conflicting_qb_title_labels_require_review():
    task = {'hash': 'a', 'name': 'The.Matrix.1999.1080p', 'qb_labels': {'title_hints': ['黑客帝国', '其他名称']}}
    view = {'tasks': [task], 'disk_files': []}
    annotate(view, {}, {})
    assert task['media']['title'] == ''
    assert task['media']['status'] == 'ambiguous'


@pytest.mark.parametrize('query', ['/vol1/Movies/Title', 'https://tracker/a', 'title?passkey=secret', 'title\npath'])
def test_full_paths_and_urls_never_sent_as_search_queries(query):
    with pytest.raises(ValueError): safe_query(query)


def test_provider_filters_novel_and_wrong_remake_year():
    lookup = TitleLookup()
    lookup.client.close()
    requests = []
    def entity(title, year, kind, desc):
        return {'labels': {'zh': {'value': title}, 'en': {'value': 'Example'}},
                'descriptions': {'en': {'value': desc}},
                'claims': {'P31': [{'mainsnak': {'datavalue': {'value': {'id': kind}}}}],
                           'P577': [{'mainsnak': {'datavalue': {'value': {'time': f'+{year}-01-01T00:00:00Z'}}}}]}}
    def handler(request):
        requests.append(str(request.url))
        if request.url.params['action'] == 'wbsearchentities':
            return httpx.Response(200, json={'search': [{'id':'Q1'}, {'id':'Q2'}, {'id':'Q3'}]})
        return httpx.Response(200, json={'entities': {'Q1': entity('原版电影', 1994, 'Q11424', 'film'), 'Q2': entity('重拍电影', 2020, 'Q11424', 'film'), 'Q3': entity('原著小说', 1994, 'Q8261', 'novel')}})
    lookup.client = httpx.Client(base_url='https://www.wikidata.org/w/api.php', transport=httpx.MockTransport(handler))
    try:
        found = lookup.search('Example', 1994)
        assert [r['id'] for r in found] == ['Q1']
        assert found[0]['year_match'] is True
        assert all('wikidata.org' in url for url in requests)
    finally: lookup.close()
