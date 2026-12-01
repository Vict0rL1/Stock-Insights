"""Un punto de tesis quitado deja rastro: se marca, no se borra.

Revision ID: 0013
Revises: 0012
Create Date: 2026-12-01

Una columna nueva, `thesis_triggers.borrado_en`, y nada más: no toca ninguna
fila. Quitar un punto de vigilancia borraba la fila, y con ella el punto
desaparecía también de las reconstrucciones de cuando existía: el análisis del
12 de una tesis que entonces vigilaba «demanda» salía sin ese punto (auditoría
del 19 oct, A4, «queda para Victor»). Victor decidió el 30 nov guardar la baja
con su fecha.

Los puntos ya borrados no se pueden recuperar: no queda nada de ellos. Los que
hay se quedan con NULL, vigentes, como estaban.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0013"
down_revision: Union[str, Sequence[str], None] = "0012"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Idempotente, como las demás: una base creada con `create_all()` sobre los
    # modelos de ahora ya puede tenerla.
    if "borrado_en" in {c["name"] for c in sa.inspect(op.get_bind()).get_columns("thesis_triggers")}:
        return
    with op.batch_alter_table("thesis_triggers") as batch:
        batch.add_column(sa.Column("borrado_en", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    """Solo si ningún punto está quitado.

    Sin la columna, un punto quitado volvería a estar vigente —la vigilancia y
    la ficha juzgarían la tesis con un punto que quitaste—, y borrar esas filas
    para evitarlo perdería el rastro que esta migración existe para guardar.
    Con alguno quitado, se niega y no toca nada.
    """
    n = op.get_bind().execute(sa.text("SELECT COUNT(*) FROM thesis_triggers WHERE borrado_en IS NOT NULL")).scalar()
    if n:
        raise RuntimeError(
            f"Hay {n} punto(s) de tesis quitado(s). Deshacer 0013 los devolvería a la vigilancia o, "
            "borrándolos, perdería su rastro. No se deshace."
        )
    with op.batch_alter_table("thesis_triggers") as batch:
        batch.drop_column("borrado_en")
