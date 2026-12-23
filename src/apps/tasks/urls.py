from django.urls import path

from . import views

app_name = "tasks"

urlpatterns = [
    path("", views.task_list, name="list"),
    path("quadro/", views.task_board, name="board"),
    path("equipe/", views.team, name="team"),
    path("nova/", views.task_create, name="create"),
    path("<int:pk>/", views.task_detail, name="detail"),
    path("<int:pk>/campo/", views.task_field, name="field"),
    path("<int:pk>/status/", views.task_move, name="move"),
    path("<int:pk>/arquivar/", views.task_archive, name="archive"),
    path("<int:pk>/atualizacao/", views.task_comment, name="comment"),
    path("<int:pk>/anexos/", views.attachment_upload, name="upload"),
    path("anexos/<int:pk>/", views.attachment_download, name="download"),
    path("anexos/<int:pk>/remover/", views.attachment_delete, name="attachment_delete"),
]
