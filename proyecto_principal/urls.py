from django.contrib import admin
from django.urls import path
from rest_framework_simplejwt.views import TokenRefreshView

from app_parqueadero.auth_api import CurrentUserView, RoleTokenObtainPairView
from app_parqueadero.views import (
    BitacoraListView,
    ConsultaEstadoVehiculoView,
    EstacionamientoEntradaView,
    EstacionamientoListView,
    VehiculoListCreateView,
)
from app_parqueadero.web_views import (
    bitacora_view,
    cobro_view,
    gestion_vehiculos_view,
    landing_view,
    login_view,
    logout_view,
    panel_principal_view,
    registro_view,
    saldar_moroso_view,
    vista_cliente_view,
)

urlpatterns = [
    # Vistas Web (ParkPulse UI)
    path('', landing_view, name='landing'),
    path('login/', login_view, name='login'),
    path('registro/', registro_view, name='registro'),
    path('logout/', logout_view, name='logout'),
    path('panel/', panel_principal_view, name='panel_principal'),
    path('gestion/', gestion_vehiculos_view, name='gestion_vehiculos'),
    path('cobro/<int:id_estacionamiento>/', cobro_view, name='cobro_salida'),
    path('moroso/<int:id_estacionamiento>/saldar/', saldar_moroso_view, name='saldar_moroso'),
    path('bitacora/', bitacora_view, name='bitacora'),
    path('cliente/', vista_cliente_view, name='vista_cliente'),

    # Admin y API REST JWT existentes
    path('admin/', admin.site.urls),
    path('api/auth/token/', RoleTokenObtainPairView.as_view(), name='token_obtain_pair'),
    path('api/auth/token/refresh/', TokenRefreshView.as_view(), name='token_refresh'),
    path('api/auth/me/', CurrentUserView.as_view(), name='current_user'),
    path('api/vehiculos/', VehiculoListCreateView.as_view(), name='api_vehiculos'),
    path('api/estacionamientos/', EstacionamientoListView.as_view(), name='api_estacionamientos'),
    path('api/estacionamientos/entrada/', EstacionamientoEntradaView.as_view(), name='api_entrada_automatica'),
    path('api/estacionamientos/estado/<str:placa>/', ConsultaEstadoVehiculoView.as_view(), name='api_consulta_estado'),
    path('api/bitacora/', BitacoraListView.as_view(), name='api_bitacora'),
]