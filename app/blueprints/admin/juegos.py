from flask import flash, redirect, render_template, request, url_for

from app.extensions import db
from app.models import Categoria, Juego
from app.services import catalogo
from app.utils.imagenes import ImagenInvalida, borrar_imagen, guardar_imagen
from app.utils.db import obtener_o_404
from app.utils.plantillas import url_listado
from app.utils.formularios import asignar_textos
from app.utils.texto import a_entero, slug_unico

from . import bp


def _volver_al_listado():
    return redirect(url_listado("admin.dashboard", **_filtros()))


POR_PAGINA_ADMIN = 10


def _filtros():
    """Filtros actuales del listado (se conservan al paginar, editar o eliminar)."""
    return {
        "categoria": request.values.get("categoria", type=int),
        "q": request.values.get("q", "").strip()[:60],
        "pagina": request.values.get("pagina", 1, type=int),
    }


@bp.route("/")
def dashboard():
    f = _filtros()
    paginacion = catalogo.buscar(categoria_id=f["categoria"], texto=f["q"], pagina=f["pagina"],
                                 por_pagina=POR_PAGINA_ADMIN, solo_activos=False)
    total = catalogo.total_juegos()
    return render_template("admin/dashboard.html", paginacion=paginacion, filtros=f,
                           total=total, activos=catalogo.total_activos(),
                           resaltar=request.args.get("resaltar", type=int))


def _guardar(juego):
    """Valida y guarda el formulario. Devuelve True si se guardó."""
    f = request.form
    nombre = f.get("nombre", "").strip()[:150]
    categoria_id = f.get("categoria_id", type=int)
    if not nombre or not categoria_id or not db.session.get(Categoria, categoria_id):
        flash("Nombre y categoría son obligatorios.", "error")
        return False
    if "en_portada" in f:
        otros = catalogo.en_portada(excluir_id=juego.id)
        if len(otros) >= Juego.MAX_PORTADA:
            nombres = ", ".join(f"“{j.nombre}”" for j in otros)
            flash(f"La portada ya tiene {Juego.MAX_PORTADA} juegos ({nombres}). Desmarca uno de ellos primero.", "error")
            return False
    try:
        nueva_imagen, aviso = guardar_imagen(request.files.get("imagen"))
    except ImagenInvalida as e:
        flash(str(e), "error")
        return False
    if aviso:
        flash(aviso, "info")

    if juego.nombre != nombre:
        juego.slug = slug_unico(Juego, nombre, juego.id)
    juego.nombre = nombre
    juego.categoria_id = categoria_id
    juego.precio = max(0, min(a_entero(f.get("precio")), 100_000_000))
    juego.orden = max(-999, min(a_entero(f.get("orden")), 999))
    juego.destacado = "destacado" in f
    juego.en_portada = "en_portada" in f
    juego.activo = "activo" in f
    asignar_textos(juego, f, Juego.CAMPOS_TEXTO)

    if nueva_imagen or "quitar_imagen" in f:
        borrar_imagen(juego.imagen)
        juego.imagen = nueva_imagen

    db.session.add(juego)
    db.session.commit()
    return True


def _listado_con_juego(juego):
    """Vuelve al listado filtrado por la categoría del juego, en la página donde quedó y resaltándolo."""
    ids = [j.id for j in catalogo.juegos(solo_activos=False, categoria_id=juego.categoria_id)]
    pagina = ids.index(juego.id) // POR_PAGINA_ADMIN + 1 if juego.id in ids else 1
    destino = url_listado("admin.dashboard", categoria=juego.categoria_id, pagina=pagina, resaltar=juego.id)
    return redirect(f"{destino}#juego-{juego.id}")


def _siguiente_orden():
    """Por categoría, el orden que deja a un juego nuevo al final: el mayor orden actual + 1 (o 1 si está vacía)."""
    maximos = dict(db.session.query(Juego.categoria_id, db.func.max(Juego.orden)).group_by(Juego.categoria_id).all())
    return {c.id: (maximos.get(c.id) or 0) + 1 for c in catalogo.categorias()}


def _formulario(juego, accion):
    if request.method == "POST" and _guardar(juego):
        flash(f"“{juego.nombre}” fue {accion}.", "ok")
        return _listado_con_juego(juego)
    return render_template("admin/juego_form.html", juego=juego,
                           portada_actual=catalogo.en_portada(excluir_id=juego.id),
                           siguientes=_siguiente_orden() if juego.id is None else None)


@bp.route("/juegos/nuevo", methods=["GET", "POST"])
def juego_nuevo():
    # Si se viene desde el listado filtrado, la categoría queda preseleccionada
    categoria = request.args.get("categoria", type=int)
    categoria_id = categoria if categoria and db.session.get(Categoria, categoria) else None
    # El orden parte al final de la categoría, para no desordenar los juegos que ya están
    siguientes = _siguiente_orden()
    inicial = categoria_id or next(iter(siguientes), None)
    return _formulario(Juego(activo=True, orden=siguientes.get(inicial, 1), categoria_id=categoria_id), "agregado")


@bp.route("/juegos/<int:id>", methods=["GET", "POST"])
def juego_editar(id):
    return _formulario(obtener_o_404(Juego, id), "actualizado")


@bp.route("/juegos/<int:id>/activo", methods=["POST"])
def juego_toggle(id):
    juego = obtener_o_404(Juego, id)
    juego.activo = not juego.activo
    db.session.commit()
    flash(f"“{juego.nombre}” ahora está {'visible' if juego.activo else 'oculto'}.", "ok")
    return _volver_al_listado()


@bp.route("/juegos/<int:id>/eliminar", methods=["POST"])
def juego_eliminar(id):
    juego = obtener_o_404(Juego, id)
    borrar_imagen(juego.imagen)
    db.session.delete(juego)
    db.session.commit()
    flash(f"“{juego.nombre}” fue eliminado.", "ok")
    return _volver_al_listado()
