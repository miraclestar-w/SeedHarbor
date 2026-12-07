import pytest
from qbclean.paths import normalize, mapped, is_root, relative, within
from qbclean.engine import file_refs, root_paths
from qbclean.models import Policy
from test_engine import fixture_snapshot, A, B


@pytest.mark.parametrize('path,expected', [
    (r'D:\Downloads\电影', 'd:/downloads/电影'), (r'\\NAS\Media\Movie', '//nas/media/movie'),
    ('//NAS/Media/Movie', '//nas/media/movie'), ('/volume1/downloads', '/volume1/downloads'),
    ('/Volumes/Media/Movie', '/Volumes/Media/Movie'), ('/mnt//pool/./downloads', '/mnt/pool/downloads')])
def test_platform_independent_paths(path, expected):
    assert normalize(path) == expected


@pytest.mark.parametrize('path', ['D:relative', r'D:\x\..\bad', r'\\?\D:\x', r'\\.\PhysicalDrive0',
                                  r'D:\x:stream', r'D:\NUL.mkv', r'D:\bad.\movie', r'\\nas', 'relative', '/data/../bad'])
def test_ambiguous_or_unsafe_path_rejected(path):
    with pytest.raises(ValueError): normalize(path)


def test_mapping_preserves_filename_case_on_linux_and_uses_longest_prefix():
    mappings = [{'from': r'D:\Downloads', 'to': '/volume1/data'},
                {'from': r'D:\Downloads\Music', 'to': '/volume2/music'}]
    assert mapped(r'd:\DOWNLOADS\Movie\Episode.MKV', mappings) == '/volume1/data/Movie/Episode.MKV'
    assert mapped(r'D:\Downloads\Music\Album.FLAC', mappings) == '/volume2/music/Album.FLAC'
    assert mapped('/downloads/Movie.MKV', [{'from': '/downloads', 'to': 'E:/Media'}]) == 'e:/media/movie.mkv'
    assert not within('d:/downloads2/file', 'd:/downloads')


def test_windows_qb_and_linux_transmission_same_file_share_references():
    snapshot = fixture_snapshot()
    snapshot['torrents'][0]['save_path'] = r'Z:\Media'
    snapshot['files'][A] = [{'name': r'Show\Episode.MKV'}]
    snapshot['files'][B] = [{'name': 'Show/Episode.MKV'}]
    snapshot['torrents'][1].update(save_path='/volume1/media', client_id='transmission')
    policy = Policy(path_maps=[{'from': 'z:/media', 'to': '/volume1/media'}])
    refs, errors = file_refs(snapshot, policy)
    assert not errors and refs['/volume1/media/Show/Episode.MKV'] == {A, B}
    assert root_paths(snapshot, policy) == ['/volume1/media']


@pytest.mark.parametrize('root', ['C:/', '//server/share/', '/'])
def test_whole_drive_or_share_root_is_not_scan_scope(root):
    assert is_root(root)
    with pytest.raises(ValueError): root_paths({'torrents': []}, Policy(scan_roots=[root]))


@pytest.mark.parametrize('name', [r'..\bad', r'C:\other\movie', '//server/share/file', '/etc/passwd'])
def test_torrent_relative_file_cannot_escape_windows_download_root(name):
    with pytest.raises(ValueError): relative(name, 'd:/downloads')


@pytest.mark.parametrize('source,target,child,expected', [
    ('/source', '/', '/source', '/'),
    ('/source', '/', '/source/movie.mkv', '/movie.mkv'),
    ('/', '/media', '/movie.mkv', '/media/movie.mkv'),
    ('/source', 'D:/', '/source', 'd:/'),
    ('D:/', '/media', 'D:/Movie.MKV', '/media/Movie.MKV')])
def test_mapping_root_endpoints(source, target, child, expected):
    assert mapped(child, [{'from': source, 'to': target}]) == expected


@pytest.mark.parametrize('name', [[], {}, None, 12])
def test_malformed_filename_marks_reference_incomplete(name):
    snapshot = fixture_snapshot()
    snapshot['files'][A] = [{'name': name, 'size': 10}]
    refs, errors = file_refs(snapshot, Policy())
    assert A in errors and all(A not in owners for owners in refs.values())
