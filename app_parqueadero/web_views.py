from decimal import Decimal
import math
import re

from django.contrib import messages
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.db import connection
from django.db.models import Q, Sum
from django.shortcuts import get_object_or_404, redirect, render

from .models import Estacionamientos, Pagos, Vehiculos
from .services import ParqueaderoService

TARIFA_HORA = Decimal('3000.00')


def _validar_datos_vehiculo(placa: str, tipo_vehiculo: str, marca: str) -> str:
    placa_norm = Vehiculos.validar_placa(placa)
    tipo_norm = (tipo_vehiculo or '').strip().capitalize()
    marca_limpia = (marca or '').strip()

    if tipo_norm in ('Carro', 'Automóvil', 'Camioneta'):
        if not re.fullmatch(r'[A-Z]{3}[0-9]{3}', placa_norm):
            raise ValidationError('Para Carro la placa debe tener 3 letras y 3 números (Ej: ABC123).')
    elif tipo_norm in ('Moto', 'Motocicleta'):
        if not re.fullmatch(r'[A-Z]{3}[0-9]{2}[A-Z]', placa_norm):
            raise ValidationError('Para Moto la placa debe tener 4 letras y 2 números en formato AAA12A (Ej: LFS28D).')
    else:
        raise ValidationError('Seleccione un tipo de vehículo válido (Carro o Moto).')

    if not marca_limpia or not all(c.isalpha() or c.isspace() for c in marca_limpia):
        raise ValidationError('La marca es obligatoria y debe contener únicamente letras.')

    return placa_norm


def _calcular_tarifa_mysql(id_estacionamiento: int) -> dict:
    with connection.cursor() as cursor:
        cursor.execute(
            'SELECT TIMESTAMPDIFF(MINUTE, hora_entrada, NOW()), NOW() '
            'FROM estacionamientos WHERE id_estacionamiento = %s',
            [id_estacionamiento],
        )
        row = cursor.fetchone()

    minutos = max(1, row[0] if row and row[0] is not None else 1)
    hora_salida_estimada = row[1] if row else None
    horas_cobradas = math.ceil(minutos / 60)
    subtotal = (Decimal(horas_cobradas) * TARIFA_HORA).quantize(Decimal('0.01'))

    return {
        'minutos': minutos,
        'horas_cobradas': horas_cobradas,
        'subtotal': subtotal,
        'hora_salida_estimada': hora_salida_estimada,
    }


def landing_view(request):
    if request.method == 'POST':
        correo = request.POST.get('correo_demo', '').strip()
        if correo:
            messages.success(request, f'¡Gracias! Hemos enviado el acceso de demostración a {correo}.')
        return redirect('landing')

    activos_qs = Estacionamientos.objects.select_related('placa_vehiculo').filter(
        estado_parqueo=Estacionamientos.ESTADO_ACTIVO
    ).order_by('-hora_entrada')

    cantidad_activos = activos_qs.count()
    capacidad = 180
    recaudo = Pagos.objects.filter(estado_pago=Pagos.ESTADO_PAGADO).aggregate(
        total=Sum('valor_total')
    )['total'] or Decimal('0.00')

    return render(request, 'app_parqueadero/landing.html', {
        'cantidad_activos': cantidad_activos,
        'disponibles': max(0, capacidad - cantidad_activos),
        'recaudo_display': f'{recaudo:,.0f}',
        'total_rotacion': Estacionamientos.objects.count(),
        'ultimos_activos': activos_qs[:3],
    })


def login_view(request):
    if request.user.is_authenticated:
        return redirect('panel_principal' if request.user.is_staff else 'vista_cliente')

    if request.method == 'POST':
        identificador = request.POST.get('username', '').strip()
        password = request.POST.get('password', '')

        if '@' in identificador:
            usuario_obj = User.objects.filter(email__iexact=identificador).first()
            username = usuario_obj.username if usuario_obj else identificador
        else:
            username = identificador

        user = authenticate(request, username=username, password=password)
        if user is not None:
            login(request, user)
            return redirect('panel_principal' if user.is_staff else 'vista_cliente')
        messages.error(request, 'Usuario/correo o contraseña incorrectos.')

    return render(request, 'app_parqueadero/login.html')


def registro_view(request):
    if request.method == 'POST':
        nombre = request.POST.get('nombre', '').strip()
        identificacion = request.POST.get('identificacion', '').strip()
        email = request.POST.get('email', '').strip()
        password = request.POST.get('password', '')
        confirmar = request.POST.get('confirmar_password', '')

        if not nombre or not identificacion or not email or not password:
            messages.error(request, 'Todos los campos son obligatorios.')
        elif password != confirmar:
            messages.error(request, 'Las contraseñas no coinciden.')
        elif User.objects.filter(username=identificacion).exists():
            messages.error(request, 'Esa identificación ya se encuentra registrada.')
        elif User.objects.filter(email__iexact=email).exists():
            messages.error(request, 'Ese correo electrónico ya está registrado.')
        else:
            partes_nombre = nombre.split(' ', 1)
            first_name = partes_nombre[0]
            last_name = partes_nombre[1] if len(partes_nombre) > 1 else ''

            user = User.objects.create_user(
                username=identificacion,
                email=email,
                password=password,
                first_name=first_name,
                last_name=last_name,
                is_staff=True,
            )
            login(request, user)
            return redirect('panel_principal')

    return render(request, 'app_parqueadero/registro.html')


def logout_view(request):
    logout(request)
    return redirect('landing')


@login_required(login_url='/login/')
def panel_principal_view(request):
    if not request.user.is_staff:
        return redirect('vista_cliente')

    if request.method == 'POST':
        tipo_vehiculo = request.POST.get('tipo_vehiculo', '').strip()
        placa = request.POST.get('placa', '').strip()
        marca = request.POST.get('marca', '').strip()

        try:
            placa_norm = _validar_datos_vehiculo(placa, tipo_vehiculo, marca)
            if not Vehiculos.objects.filter(placa=placa_norm).exists():
                ParqueaderoService.registrar_vehiculo(
                    placa=placa_norm,
                    tipo_vehiculo=tipo_vehiculo.capitalize(),
                    marca=marca.capitalize(),
                )
            est = ParqueaderoService.registrar_entrada_automatica(placa_norm)
            messages.success(
                request,
                f'Ingreso registrado para {est.placa_vehiculo_id}. Hora MySQL: {est.hora_entrada:%H:%M:%S}.',
            )
        except ValidationError as exc:
            msg = exc.messages[0] if hasattr(exc, 'messages') else str(exc)
            messages.error(request, msg)

        return redirect('panel_principal')

    activos = Estacionamientos.objects.select_related('placa_vehiculo').filter(
        estado_parqueo=Estacionamientos.ESTADO_ACTIVO
    ).order_by('-hora_entrada')

    recaudo = Pagos.objects.filter(estado_pago=Pagos.ESTADO_PAGADO).aggregate(
        total=Sum('valor_total')
    )['total'] or Decimal('0.00')

    capacidad = 180
    cantidad_activos = activos.count()

    return render(request, 'app_parqueadero/panel_principal.html', {
        'activos': activos,
        'cantidad_activos': cantidad_activos,
        'capacidad': capacidad,
        'disponibles': max(0, capacidad - cantidad_activos),
        'recaudo': recaudo,
        'total_rotacion': Estacionamientos.objects.count(),
    })


@login_required(login_url='/login/')
def gestion_vehiculos_view(request):
    if not request.user.is_staff:
        return redirect('vista_cliente')

    busqueda = request.GET.get('q', '').strip()
    tipo_filtro = request.GET.get('tipo', '').strip()

    activos = Estacionamientos.objects.select_related('placa_vehiculo').filter(
        estado_parqueo=Estacionamientos.ESTADO_ACTIVO
    ).order_by('-hora_entrada')

    if busqueda:
        activos = activos.filter(
            Q(placa_vehiculo__placa__icontains=busqueda)
            | Q(placa_vehiculo__marca__icontains=busqueda)
        )
    if tipo_filtro:
        activos = activos.filter(placa_vehiculo__tipo_vehiculo__iexact=tipo_filtro)

    return render(request, 'app_parqueadero/gestion.html', {
        'activos': activos,
        'busqueda': busqueda,
        'tipo_filtro': tipo_filtro,
    })


@login_required(login_url='/login/')
def cobro_view(request, id_estacionamiento: int):
    if not request.user.is_staff:
        return redirect('vista_cliente')

    estacionamiento = get_object_or_404(
        Estacionamientos.objects.select_related('placa_vehiculo'),
        id_estacionamiento=id_estacionamiento,
    )
    calculo = _calcular_tarifa_mysql(id_estacionamiento)

    if request.method == 'POST':
        accion = request.POST.get('accion')
        pagado = (accion == 'pagar')
        nuevo_estado = Estacionamientos.ESTADO_FINALIZADO if pagado else Estacionamientos.ESTADO_MOROSO
        estado_pago = Pagos.ESTADO_PAGADO if pagado else Pagos.ESTADO_PENDIENTE

        pago = Pagos.objects.create(
            id_estacionamiento=estacionamiento,
            valor_total=calculo['subtotal'],
            estado_pago=estado_pago,
        )
        with connection.cursor() as cursor:
            cursor.execute(
                'UPDATE estacionamientos SET hora_salida = NOW(), estado_parqueo = %s '
                'WHERE id_estacionamiento = %s',
                [nuevo_estado, id_estacionamiento],
            )

        if pagado:
            messages.success(request, f'Pago #{pago.id_pago} por ${pago.valor_total:,.0f} registrado. Barrera abierta.')
        else:
            messages.warning(request, f'ALERTA DE EVASIÓN: Placa {estacionamiento.placa_vehiculo_id} marcada como MOROSO en bitácora.')
        return redirect('panel_principal')

    return render(request, 'app_parqueadero/cobro.html', {
        'estacionamiento': estacionamiento,
        'calculo': calculo,
    })


@login_required(login_url='/login/')
def bitacora_view(request):
    if not request.user.is_staff:
        return redirect('vista_cliente')

    placa = request.GET.get('placa', '').strip()
    resultado = ParqueaderoService.consultar_bitacora(placa=placa or None, limite=50)

    return render(request, 'app_parqueadero/bitacora.html', {
        'movimientos': resultado['movimientos'],
        'hora_mysql': resultado['hora_actual_mysql'],
        'placa_filtro': placa,
    })


def vista_cliente_view(request):
    placa = request.GET.get('placa', '').strip()
    reporte = None
    calculo = None

    if placa:
        try:
            reporte = ParqueaderoService.consultar_estado_y_historial(placa)
            actual = reporte['estacionamiento_actual']
            if actual and actual.estado_parqueo == Estacionamientos.ESTADO_ACTIVO:
                calculo = _calcular_tarifa_mysql(actual.id_estacionamiento)
        except ValidationError as exc:
            messages.error(request, exc.messages[0])

    return render(request, 'app_parqueadero/cliente.html', {
        'placa_buscada': placa.upper(),
        'reporte': reporte,
        'calculo': calculo,
    })