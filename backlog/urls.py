from django.urls import path

from backlog import views

urlpatterns = [
    path("", views.board, name="board"),
    path("board/done/", views.done_rest, name="done_rest"),
    path("projects/new/", views.project_create, name="project_create"),
    path("items/new/", views.item_create, name="item_create"),
    path("items/<str:key>/", views.item_detail, name="item_detail"),
    path("items/<str:key>/notes/", views.note_create, name="note_create"),
    path("items/<str:key>/move/", views.item_move, name="item_move"),
    path("oauth/consent/<str:request_id>/", views.oauth_consent, name="oauth_consent"),
]
