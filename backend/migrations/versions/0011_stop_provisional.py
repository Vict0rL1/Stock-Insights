"""El stop por clase de un lote abierto sin histórico es provisional.

Revision ID: 0011
Revises: 0010
Create Date: 2026-11-30

Una columna nueva, `positions.stop_provisional`, y nada más: no toca ninguna
fila. Un lote abierto sin histórico con que medir su volatilidad recibía el
punto medio de su clase y quedaba congelado como «fijado al abrir»; cuando
llegaba el histórico ya no se podía bajar al medido (revisión 9). Victor decidió
el 30 nov que ese stop sea provisional y se recalcule con la regla de siempre.

Para los lotes ya guardados no hace falta la columna: se deduce del valor (es
exactamente el punto medio de su clase desde su coste, `decision.stop_guardado`)
y su fila se queda con NULL. Para los nuevos sí: un stop medido al abrir o fijado
a mano que caiga justo en el punto medio (16,5 % en acciones, la distancia de una
acción de volatilidad media) se leería como provisional y dejaría de estar
fijado. Por eso, desde aquí, cada lote dice lo que es.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0011"
down_revision: Union[str, Sequence[str], None] = "0010"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Idempotente, como las demás: una base creada con `create_all()` sobre los
    # modelos de ahora ya puede tenerla.
    if "stop_provisional" in {c["name"] for c in sa.inspect(op.get_bind()).get_columns("positions")}:
        return
    with op.batch_alter_table("positions") as batch:
        batch.add_column(sa.Column("stop_provisional", sa.Boolean(), nullable=True))


def downgrade() -> None:
    # Sin la columna, los lotes nuevos vuelven a deducirse del valor, como los de
    # antes: nada de lo que anotaste se pierde.
    with op.batch_alter_table("positions") as batch:
        batch.drop_column("stop_provisional")
