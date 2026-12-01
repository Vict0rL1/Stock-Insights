"""Cuándo se anotó cada lote en la app.

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-01

Una columna nueva, `positions.registrado_en`, y nada más: no toca ninguna fila.
`opened_at` es la fecha de compra que escribe el usuario, y puede ser de hace un
mes; un lote anotado hoy con esa fecha entraba en las reconstrucciones de ayer,
cuando la app aún no sabía nada de él (auditoría del 19 oct, A4, «queda para
Victor»). Victor decidió el 30 nov guardar cuándo se anota cada lote.

Las filas que ya hay se quedan con NULL: no se sabe cuándo se anotaron, e
inventarlo (con su `opened_at`, con la fecha de hoy) sería suponer. Se tratan
como hasta ahora, solo por su fecha de compra, y la reconstrucción que las
cuenta lo dice (`contexto_cartera.lote_abierto_en`). Exigir la fecha, como al
efectivo, las sacaría también del análisis de hoy.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0012"
down_revision: Union[str, Sequence[str], None] = "0011"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Idempotente, como las demás: una base creada con `create_all()` sobre los
    # modelos de ahora ya puede tenerla.
    if "registrado_en" in {c["name"] for c in sa.inspect(op.get_bind()).get_columns("positions")}:
        return
    with op.batch_alter_table("positions") as batch:
        batch.add_column(sa.Column("registrado_en", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    """Solo si no hay nada que perder, como la 0004 y la 0008.

    Cuándo se anotó un lote no se puede reconstruir después: quitar la columna
    con fechas dentro dejaría esos lotes como los de antes, que entran en
    cualquier reconstrucción por su fecha de compra. Con alguna fecha guardada,
    se niega y no toca nada.
    """
    n = op.get_bind().execute(sa.text("SELECT COUNT(*) FROM positions WHERE registrado_en IS NOT NULL")).scalar()
    if n:
        raise RuntimeError(
            f"Hay {n} lote(s) con su fecha de registro. Deshacer 0012 la borraría y no se puede "
            "reconstruir: no se sabría qué sabía la app de cada lote en cada fecha. No se deshace."
        )
    with op.batch_alter_table("positions") as batch:
        batch.drop_column("registrado_en")
