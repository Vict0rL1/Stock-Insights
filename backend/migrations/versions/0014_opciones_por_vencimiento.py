"""El open interest y el volumen de cada lectura de opciones, por vencimiento.

Revision ID: 0014
Revises: 0013
Create Date: 2026-12-24

Una columna nueva, `options_snapshots.por_vencimiento`, y nada más: no toca
ninguna fila. Solo se guardaban los totales, y cada día suman otros vencimientos:
el 24 dic el open interest de AAPL «subía un 461 %» porque había entrado el mensual
de enero, sin que nadie abriera una posición.

Las lecturas que hay se quedan con NULL. No se sabe qué vencimientos sumaban, ni a
qué plazo era su implícita «a 30 días» (en las empresas líquidas, de 15 a 22): se
conservan y dejan de compararse.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0014"
down_revision: Union[str, Sequence[str], None] = "0013"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Idempotente, como las demás: una base creada con `create_all()` sobre los
    # modelos de ahora ya puede tenerla.
    if "por_vencimiento" in {c["name"] for c in sa.inspect(op.get_bind()).get_columns("options_snapshots")}:
        return
    with op.batch_alter_table("options_snapshots") as batch:
        batch.add_column(sa.Column("por_vencimiento", sa.JSON(none_as_null=True), nullable=True))


def downgrade() -> None:
    """Solo si no hay nada que perder, como la 0012: el desglose de un día no se puede
    volver a pedir, porque Yahoo solo da la foto de ahora. Con alguno guardado, se
    niega y no toca nada."""
    n = op.get_bind().execute(
        sa.text("SELECT COUNT(*) FROM options_snapshots WHERE por_vencimiento IS NOT NULL")
    ).scalar()
    if n:
        raise RuntimeError(
            f"Hay {n} lectura(s) de opciones con su desglose por vencimiento. Deshacer 0014 lo borraría "
            "y no se puede reconstruir. No se deshace."
        )
    with op.batch_alter_table("options_snapshots") as batch:
        batch.drop_column("por_vencimiento")
