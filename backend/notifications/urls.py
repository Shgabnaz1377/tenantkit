from django.urls import path

from .views import MarkReadView, NotificationListView, UnreadView

urlpatterns = [
    path("me/notifications/", NotificationListView.as_view(), name="notifications"),
    path("me/notifications/unread/", UnreadView.as_view(), name="notifications-unread"),
    path("me/notifications/read/", MarkReadView.as_view(), name="notifications-read"),
]
