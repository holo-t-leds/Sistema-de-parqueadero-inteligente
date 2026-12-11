import hashlib

from django.contrib import messages
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.db.models import Q, Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from .forms import RegistroUsuarioForm
from .models import Estacionamientos, Pagos, Vehiculos
from .services import ParqueaderoService


MAX_INTENTOS_LOGIN = 5
BLOQUEO_LOGIN_SEGUNDOS = 300


def _clave_bloqueo_login(request, identificador: str) -> str:
    ip = request.META.get('REMOTE_ADDR', 'unknown')
    digest = hashlib.sha256(f'{ip}:{identificador.lower()}'.encode('utf-8')).hexdigest()
    return f'login_intentos_{digest}'


def landing_view(request):
    if request.method == 'POST':
        correo = request.POST.get('correo_demo', '').strip()
        if correo:
            messages.success(
                request,
                f'¡Gracias! Hemos enviado el acceso de demostración a {correo}.',
            )
        return redirect('landing')

    cantidad_activos = Estacionamientos.objects.filter(
        estado_parqueo=Estacionamientos.ESTADO_ACTIVO
    ).count()
    capacidad = 180

    # Por confidencialidad, la portada pública no expone recaudo financiero ni placas reales
    return render(request, 'app_parqueadero/landing.html', {
        'cantidad_activos': cantidad_activos,
        'disponibles': max(0, capacidad - cantidad_activos),
        'recaudo_display': '—',
        'total_rotacion': Estacionamientos.objects.count(),
        'ultimos_activos': [],
    })


def login_view(request):
    if request.user.is_authenticated:
        return redirect('panel_principal' if request.user.is_staff else 'vista_cliente')

    if request.method == 'POST':
        identificador = request.POST.get('username', '').strip()
        password = request.POST.get('password', '')
        clave_bloqueo = _clave_bloqueo_login(request, identificador)
        intentos = cache.get(clave_bloqueo, 0)

        if intentos >= MAX_INTENTOS_LOGIN:
            messages.error(
                request,
                'Demasiados intentos fallidos. Intenta nuevamente en 5 minutos.',
            )
            return render(request, 'app_parqueadero/login.html', status=429)

        if '@' in identificador:
            usuario_obj = User.objects.filter(email__iexact=identificador).first()
            username = usuario_obj.username if usuario_obj else identificador
        else:
            username = identificador

        user = authenticate(request, username=username, password=password)
        if user is not None:
            cache.delete(clave_bloqueo)
            login(request, user)
            return redirect('panel_principal' if user.is_staff else 'vista_cliente')

        cache.set(clave_bloqueo, intentos + 1, timeout=BLOQUEO_LOGIN_SEGUNDOS)
        messages.error(request, 'Usuario/correo o contraseña incorrectos.')

    return render(request, 'app_parqueadero/login.html')


def registro_view(request):
    if request.user.is_authenticated:
        return redirect('panel_principal' if request.user.is_staff else 'vista_cliente')

    if request.method == 'POST':
        form = RegistroUsuarioForm(request.POST)
        if form.is_valid():
            nombre = form.cleaned_data['nombre']
            partes_nombre = nombre.split(' ', 1)
            user = User.objects.create_user(
                username=form.cleaned_data['identificacion'],
                email=form.cleaned_data['email'],
                password=form.cleaned_data['password'],
                first_name=partes_nombre[0],
                last_name=partes_nombre[1] if len(partes_nombre) > 1 else '',
                is_staff=False,
                is_superuser=False,
            )
            login(request, user)
            return redirect('vista_cliente')

        for _, errores in form.errors.items():
            for error in errores:
                messages.error(request, error)

    return render(request, 'app_parqueadero/registro.html')


@require_POST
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
            est = ParqueaderoService.registrar_vehiculo_y_entrada(
                placa=placa,
                tipo_vehiculo=tipo_vehiculo,
                marca=marca,
            )
            messages.success(
                request,
                f'Ingreso registrado para {est.placa_vehiculo_id}. Hora MySQL: {est.hora_entrada:%H:%M:%S}.',
            )
        except ValidationError as exc:
            msg = exc.messages[0] if hasattr(exc, 'messages') else str(exc)
            messages.error(request, msg)

        return redirect('panel_principal')

    activos = list(
        Estacionamientos.objects.select_related('placa_vehiculo').filter(
            estado_parqueo=Estacionamientos.ESTADO_ACTIVO
        ).order_by('-hora_entrada')
    )
    hora_motor = ParqueaderoService._obtener_hora_motor()
    for item in activos:
        item.excede_limite = item.esta_vencido(referencia=hora_motor)

    morosos = list(
        Estacionamientos.objects.select_related('placa_vehiculo').filter(
            estado_parqueo=Estacionamientos.ESTADO_MOROSO
        ).order_by('-hora_salida')
    )
    pagos_pendientes_map = {
        p.id_estacionamiento_id: p
        for p in Pagos.objects.filter(
            id_estacionamiento__in=morosos,
            estado_pago=Pagos.ESTADO_PENDIENTE,
        )
    }
    for m in morosos:
        pago_p = pagos_pendientes_map.get(m.id_estacionamiento)
        m.deuda_total = (
            pago_p.valor_total
            if pago_p
            else ParqueaderoService.calcular_estadia_y_valor(m.id_estacionamiento)['subtotal']
        )

    recaudo = (
        Pagos.objects.filter(estado_pago=Pagos.ESTADO_PAGADO).aggregate(
            total=Sum('valor_total')
        )['total']
        or 0
    )

    capacidad = 180
    cantidad_activos = len(activos)

    return render(request, 'app_parqueadero/panel_principal.html', {
        'activos': activos,
        'morosos': morosos,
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

    base_qs = Estacionamientos.objects.select_related('placa_vehiculo').filter(
        estado_parqueo=Estacionamientos.ESTADO_ACTIVO
    ).order_by('-hora_entrada')

    total_activos = base_qs.count()
    total_carros = base_qs.filter(placa_vehiculo__tipo_vehiculo__iexact='Carro').count()
    total_motos = base_qs.filter(placa_vehiculo__tipo_vehiculo__iexact='Moto').count()

    activos_qs = base_qs
    if busqueda:
        activos_qs = activos_qs.filter(
            Q(placa_vehiculo__placa__icontains=busqueda)
            | Q(placa_vehiculo__marca__icontains=busqueda)
        )
    if tipo_filtro:
        activos_qs = activos_qs.filter(placa_vehiculo__tipo_vehiculo__iexact=tipo_filtro)

    activos = list(activos_qs)
    for item in activos:
        calc = ParqueaderoService.calcular_estadia_y_valor(item.id_estacionamiento)
        item.minutos_transcurridos = calc['minutos']
        item.horas_cobradas = calc['horas_cobradas']
        item.subtotal_estimado = calc['subtotal']
        item.excede_limite = calc['excede_limite']

    return render(request, 'app_parqueadero/gestion.html', {
        'activos': activos,
        'busqueda': busqueda,
        'tipo_filtro': tipo_filtro,
        'total_activos': total_activos,
        'total_carros': total_carros,
        'total_motos': total_motos,
    })


@login_required(login_url='/login/')
def cobro_view(request, id_estacionamiento: int):
    if not request.user.is_staff:
        return redirect('vista_cliente')

    estacionamiento = get_object_or_404(
        Estacionamientos.objects.select_related('placa_vehiculo'),
        id_estacionamiento=id_estacionamiento,
    )

    if (
        estacionamiento.estado_parqueo != Estacionamientos.ESTADO_ACTIVO
        or Pagos.objects.filter(id_estacionamiento=estacionamiento).exists()
    ):
        messages.error(
            request,
            'Este estacionamiento ya fue liquidado o cuenta con un pago registrado.',
        )
        return redirect('panel_principal')

    calculo = ParqueaderoService.calcular_estadia_y_valor(id_estacionamiento)

    if request.method == 'POST':
        accion = request.POST.get('accion', '').strip()
        if accion not in ('pagar', 'evasion'):
            messages.error(request, 'Acción de cobro inválida.')
            return redirect('cobro_salida', id_estacionamiento=id_estacionamiento)

        pagado = accion == 'pagar'
        try:
            pago = ParqueaderoService.liquidar_salida(id_estacionamiento, pagado=pagado)
        except ValidationError as exc:
            msg = exc.messages[0] if hasattr(exc, 'messages') else str(exc)
            messages.error(request, msg)
            return redirect('panel_principal')

        if pagado:
            messages.success(
                request,
                f'Pago #{pago.id_pago} por ${pago.valor_total:,.0f} registrado. Barrera abierta.',
            )
        else:
            messages.warning(
                request,
                f'ALERTA DE EVASIÓN: Placa {estacionamiento.placa_vehiculo_id} marcada como MOROSO en bitácora.',
            )
        return redirect('panel_principal')

    return render(request, 'app_parqueadero/cobro.html', {
        'estacionamiento': estacionamiento,
        'calculo': calculo,
    })


@login_required(login_url='/login/')
@require_POST
def saldar_moroso_view(request, id_estacionamiento: int):
    if not request.user.is_staff:
        return redirect('vista_cliente')

    try:
        pago = ParqueaderoService.saldar_moroso(id_estacionamiento)
        placa = pago.id_estacionamiento.placa_vehiculo_id
        messages.success(
            request,
            f'Deuda de {placa} saldada (${pago.valor_total:,.0f} COP). Estado actualizado a Pagado.',
        )
    except ValidationError as exc:
        msg = exc.messages[0] if hasattr(exc, 'messages') else str(exc)
        messages.error(request, msg)

    return redirect('panel_principal')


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


@login_required(login_url='/login/')
def vista_cliente_view(request):
    if request.method == 'POST':
        placa_nueva = request.POST.get('placa_nueva', '').strip().upper()
        tipo_vehiculo = request.POST.get('tipo_vehiculo', '').strip()
        marca = request.POST.get('marca', '').strip()

        try:
            placa_norm = ParqueaderoService.validar_formato_por_tipo(
                placa_nueva,
                tipo_vehiculo,
                marca,
            )
            vehiculo_existente = Vehiculos.objects.filter(placa=placa_norm).first()

            if vehiculo_existente is None:
                vehiculo_obj = ParqueaderoService.registrar_vehiculo(
                    placa=placa_norm,
                    tipo_vehiculo=tipo_vehiculo,
                    marca=marca,
                    usuario=request.user,
                    validar_estricto=False,
                )
                request.session['ultima_placa_cliente'] = placa_norm
                messages.success(
                    request,
                    f'Vehículo {placa_norm} ({vehiculo_obj.marca}) registrado correctamente.',
                )
                return redirect(f'{request.path}?placa={placa_norm}')

            if vehiculo_existente.pertenece_a(request.user):
                request.session['ultima_placa_cliente'] = placa_norm
                messages.warning(
                    request,
                    f'La placa {placa_norm} ya estaba registrada ({vehiculo_existente.marca}).',
                )
                return redirect(f'{request.path}?placa={placa_norm}')

            messages.error(
                request,
                'Esta placa ya está registrada por otro usuario o por administración. '
                'No tienes autorización para asociarla a tu cuenta.',
            )
        except ValidationError as exc:
            msg = exc.messages[0] if hasattr(exc, 'messages') else str(exc)
            messages.error(request, msg)

    placa_get = request.GET.get('placa', '').strip().upper()
    placa = placa_get or request.session.get('ultima_placa_cliente', '')
    vehiculo = None
    estacionamiento_actual = None
    calculo = None
    historial = []

    if placa:
        try:
            placa_norm = Vehiculos.validar_placa(placa)
            vehiculo_check = Vehiculos.objects.filter(placa=placa_norm).first()

            if vehiculo_check is not None and not vehiculo_check.pertenece_a(request.user):
                request.session.pop('ultima_placa_cliente', None)
                messages.error(
                    request,
                    'No tienes permiso para consultar la información de esa placa.',
                )
            else:
                reporte = ParqueaderoService.consultar_estado_y_historial(placa_norm)
                request.session['ultima_placa_cliente'] = placa_norm

                vehiculo = reporte.get('vehiculo')
                estacionamiento_actual = reporte.get('estacionamiento_actual')

                if (
                    estacionamiento_actual
                    and estacionamiento_actual.estado_parqueo == Estacionamientos.ESTADO_ACTIVO
                ):
                    calculo = ParqueaderoService.calcular_estadia_y_valor(
                        estacionamiento_actual.id_estacionamiento
                    )

                registros = list(
                    Estacionamientos.objects.filter(placa_vehiculo=placa_norm).order_by(
                        '-hora_entrada'
                    )[:10]
                )
                pagos_map = {
                    p.id_estacionamiento_id: p
                    for p in Pagos.objects.filter(id_estacionamiento__in=registros)
                }
                for reg in registros:
                    pago = pagos_map.get(reg.id_estacionamiento)
                    reg.ya_salio = (
                        reg.hora_salida is not None
                        and reg.estado_parqueo != Estacionamientos.ESTADO_ACTIVO
                    )
                    reg.ya_pago = (
                        pago is not None and pago.estado_pago == Pagos.ESTADO_PAGADO
                    )
                    reg.estado_pago = pago.estado_pago if pago else None
                    reg.valor_pagado = pago.valor_total if pago else None
                    historial.append(reg)

        except ValidationError as exc:
            if placa_get:
                msg = exc.messages[0] if hasattr(exc, 'messages') else str(exc)
                messages.error(request, msg)
            else:
                request.session.pop('ultima_placa_cliente', None)

    mis_vehiculos = Vehiculos.objects.filter(usuario=request.user).order_by('placa')

    return render(request, 'app_parqueadero/cliente.html', {
        'placa_buscada': placa,
        'vehiculo': vehiculo,
        'estacionamiento_actual': estacionamiento_actual,
        'calculo': calculo,
        'historial': historial,
        'mis_vehiculos': mis_vehiculos,
    })
