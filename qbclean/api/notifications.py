"""Notification settings and Bark test delivery routes."""
from fastapi import APIRouter, HTTPException

from ..models import NotificationSettings, NotificationTestRequest


def create_router(*, current_state, settings_writable_required, save, save_notification_secret):
    router = APIRouter()

    @router.get('/api/notifications')
    def get_notifications():
        state = current_state()
        with state.lock:
            return {
                'settings': state.notifications.public(),
                'status': state.notifier.status(),
            }

    @router.post('/api/notifications')
    def update_notifications(req: NotificationSettings):
        state = current_state()
        with state.lock:
            settings_writable_required()
            previous = state.notifications
            merged = req.model_copy(deep=True)
            if merged.clear_bark_url:
                merged.bark_url = ''
            elif not merged.bark_url and previous.bark_url:
                merged.bark_url = previous.bark_url
            merged.clear_bark_url = False
            state.notifications = merged
            save('notifications.json', merged.model_dump(exclude={'bark_url', 'clear_bark_url'}))
            save_notification_secret(merged.bark_url)
            return {
                'ok': True,
                'settings': state.notifications.public(),
                'status': state.notifier.status(),
            }

    @router.post('/api/notifications/test')
    def test_notifications(req: NotificationTestRequest):
        state = current_state()
        with state.lock:
            base = state.notifications.model_copy(deep=True)
        if req.bark_url.strip():
            base.bark_url = req.bark_url.strip().rstrip('/')
        if req.bark_group.strip():
            base.bark_group = req.bark_group.strip()
        if req.bark_sound is not None:
            base.bark_sound = req.bark_sound.strip()
        try:
            result = state.notifier.send_test(base)
        except (ValueError, RuntimeError) as exc:
            raise HTTPException(400, str(exc)) from None
        return {'ok': True, 'sent_at': result['sent_at'], 'message': 'Bark 测试通知已发送，请查看手机/桌面通知'}

    return router
