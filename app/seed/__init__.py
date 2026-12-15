"""Crea tablas y carga datos iniciales. Es idempotente: solo inserta lo que falta."""
import click
from flask import current_app

from app.extensions import db
from app.models import Ajuste, Bloque, Categoria, Juego, Usuario
from app.models.usuario import ROL_ADMIN, ROL_SUPERADMIN

from . import data


# Columnas agregadas después de la primera versión: (tabla, columna, definición SQL)
COLUMNAS_NUEVAS = [
    ("usuario", "rol", f"VARCHAR(20) NOT NULL DEFAULT '{ROL_ADMIN}'"),
    ("juego", "en_portada", "BOOLEAN NOT NULL DEFAULT FALSE"),
    ("usuario", "token_sesion", "VARCHAR(64)"),
]


def _migrar_columnas():
    """Agrega columnas nuevas a tablas existentes (create_all no modifica tablas ya creadas).
    Devuelve las columnas agregadas en esta ejecución."""
    from sqlalchemy import inspect, text
    insp, agregadas = inspect(db.engine), []
    for tabla, columna, definicion in COLUMNAS_NUEVAS:
        if columna not in {c["name"] for c in insp.get_columns(tabla)}:
            with db.engine.begin() as con:
                con.execute(text(f"ALTER TABLE {tabla} ADD COLUMN {columna} {definicion}"))
            agregadas.append((tabla, columna))
    return agregadas


def _marcar_portada_inicial():
    """Al crear la columna en_portada, marca los juegos que ya se veían en la portada."""
    from app.services import catalogo
    for juego in catalogo.destacados(Juego.MAX_PORTADA):
        juego.en_portada = True


def _usuarios():
    """Crea el admin y el super admin si aún no existen."""
    cfg = current_app.config
    for rol, usuario, clave in ((ROL_ADMIN, cfg["ADMIN_USER"], cfg["ADMIN_PASSWORD"]),
                                (ROL_SUPERADMIN, cfg["SUPERADMIN_USER"], cfg["SUPERADMIN_PASSWORD"])):
        if not Usuario.query.filter_by(rol=rol).first() and not Usuario.query.filter_by(username=usuario).first():
            nuevo = Usuario(username=usuario, rol=rol)
            nuevo.set_password(clave)
            db.session.add(nuevo)


def _ajustes():
    """Crea las claves nuevas, elimina las que ya no existen (p. ej. SEO, que pasó a seo_config) y
    actualiza los textos que siguen siendo de ejemplo de una versión anterior (nunca los editados)."""
    existentes = {a.clave: a for a in Ajuste.query.all()}
    for clave, valor in data.AJUSTES.items():
        if clave not in existentes:
            db.session.add(Ajuste(clave=clave, valor=valor))
        elif existentes[clave].valor in data.TEXTOS_ANTERIORES.get(clave, ()):
            existentes[clave].valor = valor
    for clave, ajuste in existentes.items():
        if clave not in data.AJUSTES:
            db.session.delete(ajuste)


def _bloques():
    if not Bloque.query.first():
        for i, b in enumerate(data.BLOQUES, start=1):
            db.session.add(Bloque(orden=i, **b))
        return
    # Base ya creada: actualiza respuestas de ejemplo antiguas y agrega preguntas nuevas
    faqs = {b.titulo: b for b in Bloque.query.filter_by(tipo="faq").all()}
    semilla = {b["titulo"]: b for b in data.BLOQUES if b["tipo"] == "faq"}
    for titulo, anteriores in data.FAQ_ANTERIORES.items():
        if titulo in faqs and faqs[titulo].texto in anteriores:
            faqs[titulo].texto = semilla[titulo]["texto"]
    orden = max([b.orden or 0 for b in faqs.values()], default=0)
    for titulo in data.FAQ_NUEVAS:
        if titulo not in faqs:
            orden += 1
            db.session.add(Bloque(orden=orden, **semilla[titulo]))


def _catalogo():
    if Categoria.query.first():
        return
    cats = {}
    for orden, c in enumerate(data.CATEGORIAS, start=1):
        cats[c["slug"]] = Categoria(orden=orden, **c)
        db.session.add(cats[c["slug"]])
    for i, j in enumerate(data.JUEGOS):
        j = dict(j)
        db.session.add(Juego(categoria=cats[j.pop("categoria")], orden=(i % 3) + 1, **j))
    db.session.flush()
    for slug in data.PORTADA:
        juego = Juego.query.filter_by(slug=slug).first()
        if juego:
            juego.en_portada = True


def _zona_infantil_a_carros():
    """Convierte la categoría de ejemplo "Zona Infantil" en "Carros de Comida" (solo si nadie la
    renombró en el admin) y oculta sus juegos de ejemplo, que ya no corresponden."""
    cat = Categoria.query.filter_by(slug="zona-infantil", nombre="Zona Infantil").first()
    if not cat or Categoria.query.filter_by(slug="carros-de-comida").first():
        return
    nueva = next(c for c in data.CATEGORIAS if c["slug"] == "carros-de-comida")
    cat.slug, cat.nombre, cat.descripcion = nueva["slug"], nueva["nombre"], nueva["descripcion"]
    if cat.icono in ("smile", "horse", "star"):
        cat.icono = nueva["icono"]
    for juego in Juego.query.filter(Juego.slug.in_(data.ZONA_INFANTIL_EJEMPLOS), Juego.categoria_id == cat.id):
        juego.activo = False
        juego.en_portada = False


def _iconos_categorias():
    """Actualiza el ícono de las categorías que siguen con el de ejemplo de una versión anterior."""
    actuales = {c["slug"]: c["icono"] for c in data.CATEGORIAS}
    for cat in Categoria.query.all():
        if data.ICONOS_ANTERIORES.get(cat.slug) == cat.icono and cat.slug in actuales:
            cat.icono = actuales[cat.slug]


def recargar_catalogo():
    """Reemplaza TODAS las categorías y juegos por los de seed/data.py (borra sus fotos)."""
    from app.utils.imagenes import borrar_imagen
    for juego in Juego.query.all():
        borrar_imagen(juego.imagen)
        db.session.delete(juego)
    Categoria.query.delete()
    db.session.flush()
    _catalogo()
    db.session.commit()


def registrar_comandos(app):
    @app.cli.command("recargar-catalogo")
    @click.option("--si", is_flag=True, help="Confirma sin preguntar.")
    def recargar_catalogo_cmd(si):
        """Reemplaza categorías y juegos por los datos de ejemplo (¡borra los actuales!)."""
        total = Juego.query.count()
        if not si:
            click.confirm(f"Se eliminarán {total} juegos y sus fotos. ¿Continuar?", abort=True)
        recargar_catalogo()
        click.echo(f"Catálogo recargado: {Categoria.query.count()} categorías, {Juego.query.count()} juegos.")


def inicializar_db():
    db.create_all()
    agregadas = _migrar_columnas()
    for paso in (_usuarios, _ajustes, _bloques, _catalogo, _zona_infantil_a_carros, _iconos_categorias):
        paso()
    db.session.flush()
    if ("juego", "en_portada") in agregadas:
        _marcar_portada_inicial()
    db.session.commit()
