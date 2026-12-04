from django.urls import path

from . import views

app_name = "helpdesk"

urlpatterns = [
    path("", views.board, name="board"),
    path("lista/", views.ticket_list, name="list"),
    path("novo/", views.ticket_create, name="create"),
    path("<int:pk>/", views.ticket_detail, name="detail"),
    path("<int:pk>/editar/", views.ticket_update, name="update"),
    path("<int:pk>/situacao/", views.ticket_move, name="move"),
    path("<int:pk>/responsavel/", views.ticket_assign, name="assign"),
    path("<int:pk>/comentario/", views.ticket_comment, name="comment"),
]
