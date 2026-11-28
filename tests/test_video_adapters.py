import io
import json
import unittest
from contextlib import contextmanager, nullcontext
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, Mock, patch
from urllib.parse import urlsplit

from studio import video_adapters
from studio.delivery import DeliveryRejected, DeliveryUnknown

YT = {'platform': 'youtube', 'target': 'UC' + 'a' * 22, 'token': 'LOCAL-TOKEN'}
TT = {'platform': 'tiktok', 'target': 'owner123', 'token': 'LOCAL-TOKEN'}
MEDIA = {'kind': 'video', 'url': 'https://cdn.example.com/news.mp4', 'title': 'Сегодня',
         'privacy': 'unlisted', 'made_for_kids': False}
MP4 = b'\x00\x00\x00\x18ftypisom' + b'\x00' * 32
LOCATION = 'https://www.googleapis.com/upload/youtube/v3/videos?uploadType=resumable&upload_id=abc-123'
PID = 'v_inbox_url~v2.123456789'


def tiktok(data):
    return {'error': {'code': 'ok', 'message': '', 'log_id': '123'}, 'data': data}


def response(status, raw=b'', headers=None, length=None):
    res = MagicMock()
    res.__enter__.return_value = res
    res.status = status
    res.length = len(raw) if length is None else length
    res.read.side_effect = io.BytesIO(raw).read
    res.getheader.side_effect = (headers or {}).get
    return res


class VideoAdapterTests(unittest.TestCase):

    def test_verification_matches_selected_channel_or_open_id(self):
        for account, method, result, name in [
                (YT, 'channels?part=snippet&mine=true', {'items': [
                    {'id': YT['target'], 'snippet': {'title': 'News'}}]}, 'News'),
                (TT, 'user/info/?fields=open_id,display_name', tiktok({'user': {
                    'open_id': TT['target'], 'display_name': 'Publisher'}}), 'Publisher')]:
            call = Mock(return_value=result)
            self.assertEqual(video_adapters.verify(account, call), {'target': account['target'], 'remote_name': name})
            call.assert_called_once_with(method)
            with self.assertRaises(DeliveryRejected):
                video_adapters.verify(dict(account, target='different'), call)

    def test_inbox_only_submits_video_and_polls_same_id_until_handoff(self):
        call = Mock(side_effect=[tiktok({'publish_id': PID}), tiktok({'status': 'PROCESSING_DOWNLOAD'}),
                                 tiktok({'status': 'SEND_TO_USER_INBOX'})])
        media = {'kind': 'video', 'url': MEDIA['url']}
        receipt = video_adapters.publish(TT, 'Подпись для автора', media, call, nullcontext)
        self.assertEqual(receipt['remote_id'], PID)
        self.assertEqual(receipt['target'], TT['target'])
        self.assertTrue(receipt['pending'])
        first = call.call_args
        self.assertEqual(first.args[:2], ('post/publish/inbox/video/init/', {'source_info': {
            'source': 'PULL_FROM_URL', 'video_url': MEDIA['url']}}))
        self.assertTrue(first.kwargs.get('write', first.args[2] if len(first.args) > 2 else False))
        second = video_adapters.publish(TT, '', media, call, nullcontext, pending=receipt)
        self.assertEqual(second['started_at'], receipt['started_at'])
        self.assertEqual(video_adapters.publish(TT, '', media, call, nullcontext, pending=second),
                         {'handoff': True, 'post_id': PID})
        self.assertEqual([c.args[:2] for c in call.call_args_list[1:]],
                         [('post/publish/status/fetch/', {'publish_id': PID})] * 2)

    def test_receipt_bound_to_account_and_timeout_never_resubmits(self):
        ref = {'platform': 'tiktok', 'pending': True, 'target': TT['target'], 'remote_id': PID,
               'started_at': datetime.now(timezone.utc).isoformat()}
        for change in [{'target': 'other'}, {'remote_id': 'https://user:secret@host/'},
                       {'platform': 'youtube'}, {'started_at': 'bad'}]:
            call = Mock()
            with self.assertRaises(DeliveryUnknown):
                video_adapters.publish(TT, '', {}, call, nullcontext, pending={**ref, **change})
            call.assert_not_called()
        ref['started_at'] = (datetime.now(timezone.utc) - timedelta(minutes=6)).isoformat()
        call = Mock(return_value=tiktok({'status': 'PROCESSING_DOWNLOAD'}))
        with self.assertRaises(DeliveryUnknown):
            video_adapters.publish(TT, '', {}, call, nullcontext, pending=ref)
        self.assertFalse(any(c.args[0].endswith('init/') for c in call.call_args_list))

    def test_ambiguous_inbox_ack_or_unknown_status_never_indicates_publication(self):
        for result in [tiktok({}), {'data': {'publish_id': PID}}, tiktok({'publish_id': 'X'*65})]:
            with self.assertRaises(DeliveryUnknown):
                video_adapters.publish(TT, '', MEDIA, Mock(return_value=result), nullcontext)
        with self.assertRaises(DeliveryRejected):
            video_adapters.publish(TT, '', MEDIA, Mock(return_value={'error': {'code': 'url_ownership_unverified'}}), nullcontext)
        ref = video_adapters.publish(TT, '', MEDIA, Mock(return_value=tiktok({'publish_id': PID})), nullcontext)
        for status, error in [('FAILED', DeliveryRejected), ('unexpected', DeliveryUnknown)]:
            with self.assertRaises(error):
                video_adapters.publish(TT, '', {}, Mock(return_value=tiktok({'status': status})), nullcontext, pending=ref)
        self.assertEqual(video_adapters.publish(TT, '', {}, Mock(return_value=tiktok({'status': 'PUBLISH_COMPLETE'})),
                                              nullcontext, pending=ref), {'handoff': True, 'post_id': PID})

    def upload(self, source=None, location=LOCATION, final=None, media=MEDIA):
        source = source or response(200, MP4, {'Content-Type': 'video/mp4'})
        resource = {'id': 'vid1234567A', 'snippet': {'channelId': YT['target']},
                    'status': {'privacyStatus': 'unlisted', 'uploadStatus': 'uploaded'}}
        final = final or response(201, json.dumps(resource).encode())
        self.source = MagicMock()
        self.source.getresponse.return_value = source
        init, upload = MagicMock(), MagicMock()
        init.getresponse.return_value = response(200, headers={'Location': location})
        upload.getresponse.return_value = final
        self.requests = []
        self.locked = False

        @contextmanager
        def guard():
            self.assertFalse(self.locked)
            self.locked = True
            try:
                yield
            finally:
                self.locked = False

        def record(verb, path, body=None, headers=None):
            value = body.read() if hasattr(body, 'read') else body
            self.requests.append((verb, path, value, headers, self.locked))
        self.source.request.side_effect = init.request.side_effect = upload.request.side_effect = record
        with patch('studio.video_upload.validate_public_url', return_value=(urlsplit(MEDIA['url']), '8.8.8.8')), \
             patch('studio.video_upload.PinnedHTTPS', return_value=self.source) as pinned, \
             patch('studio.video_upload.http.client.HTTPSConnection', side_effect=[init, upload]) as google:
            self.pinned = pinned
            self.google = google
            return video_adapters.publish(YT, 'Описание', media, Mock(), guard)

    def test_streams_owner_source_separately_and_writes_metadata_then_mp4_under_guard(self):
        self.assertEqual(self.upload(), 'vid1234567A')
        self.pinned.assert_called_once_with('cdn.example.com', '8.8.8.8', 443)
        self.assertEqual([c.args[0] for c in self.google.call_args_list], ['www.googleapis.com'] * 2)
        get, post, put = self.requests
        self.assertEqual([x[0] for x in self.requests], ['GET', 'POST', 'PUT'])
        self.assertFalse(get[4])
        self.assertNotIn('Authorization', get[3])
        self.assertEqual([post[4], put[4]], [True, True])
        self.assertEqual([post[3]['Authorization'], put[3]['Authorization']], ['Bearer LOCAL-TOKEN'] * 2)
        self.assertEqual(put[2], MP4)
        self.assertEqual(put[3]['Content-Length'], str(len(MP4)))
        resource = json.loads(post[2])
        self.assertEqual(resource['status'], {'privacyStatus': 'unlisted', 'selfDeclaredMadeForKids': False})
        self.assertEqual(resource['snippet']['title'], 'Сегодня')

    def test_foreign_or_ambiguous_location_stops_before_final_put(self):
        for location in [LOCATION.replace('www.google', 'else.google'), LOCATION.replace('https:', 'http:'),
                         LOCATION.replace('/upload/', '/bad/'), LOCATION + '&upload_id=two', LOCATION+'#secret',
                         LOCATION + '&onBehalfOfContentOwner=someone',
                         LOCATION.replace('www.googleapis.com', 'evil@www.googleapis.com')]:
            with self.subTest(location=location), self.assertRaises(DeliveryRejected):
                self.upload(location=location)
            self.assertEqual([r[0] for r in self.requests], ['GET', 'POST'])

    def test_oversize_truncated_or_redirected_source_rejected_before_google_auth(self):
        for src in [response(302, headers={'Location': 'https://other.example.com/video.mp4'}),
                    response(200, MP4, {'Content-Type': 'video/mp4'}, len(MP4)+10),
                    response(200, MP4, {'Content-Type': 'video/mp4'}, 128*1024*1024+1),
                    response(200, b'text', {'Content-Type': 'text/html'})]:
            with self.assertRaises(DeliveryRejected):
                self.upload(source=src)
            self.google.assert_not_called()

    def test_incomplete_final_upload_is_unknown_and_never_retried(self):
        for result in [response(308), response(503), response(201, b'{}'),
                       response(201, b'{"id":"vid1234567A","snippet":{"channelId":"wrong"}}')]:
            with self.assertRaises(DeliveryUnknown):
                self.upload(final=result)
            self.assertEqual([r[0] for r in self.requests].count('PUT'), 1)

    def test_missing_explicit_privacy_or_audience_rejects_before_network(self):
        for key in ['privacy', 'made_for_kids']:
            media = dict(MEDIA)
            del media[key]
            with self.assertRaises(DeliveryRejected), patch('studio.video_upload.validate_public_url') as resolve:
                video_adapters.publish(YT, '', media, Mock(), nullcontext)
            resolve.assert_not_called()

    def test_slow_read_schedules_next_poll_after_the_response(self):
        start = datetime(2026, 1, 1, tzinfo=timezone.utc)
        receipt = {'platform': 'tiktok', 'pending': True, 'target': TT['target'], 'remote_id': PID,
                   'started_at': start.isoformat()}
        times = [start + timedelta(seconds=20)]
        def slow_poll(*args):
            times[0] += timedelta(seconds=15)
            raise DeliveryRejected('Read timed out')
        with patch('studio.video_adapters.datetime', wraps=datetime) as clock:
            clock.now.side_effect = lambda tz: times[0]
            result = video_adapters.publish(TT, '', {}, slow_poll, nullcontext, pending=receipt)
        self.assertGreater(datetime.fromisoformat(result['next_check_at']), times[0])

    def test_explicit_synthetic_media_declaration_is_forwarded_for_both_answers(self):
        for answer in (False, True):
            self.upload(media={**MEDIA, 'is_ai_generated': answer})
            metadata = json.loads(self.requests[1][2])
            self.assertIs(metadata['status'].get('containsSyntheticMedia'), answer)
        with self.assertRaises(DeliveryRejected):
            self.upload(media={**MEDIA, 'is_ai_generated': 'false'})
