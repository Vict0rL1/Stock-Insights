"""El correo que falta mandar de una alerta que saltó con la app abierta.

Revision ID: 0015
Revises: 0014
Create Date: 2026-12-25

Una columna nueva, `alerts.aviso_pendiente`, y nada más: no toca ninguna fila. Abrir
Inicio o Mi cartera también evalúa las alertas, y una salta UNA vez: si le tocaba a la
pantalla, la vigilancia la encontraba ya gastada y el correo no salía nunca, aunque la
pestaña llevara horas sin que nadie la mirara.

Las alertas que hay se quedan con NULL, que es «nada pendiente»: las que ya saltaron no
mandan ahora un correo de octubre.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0015"
down_revision: Union[str, Sequence[str], None] = "0014"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Idempotente, como las demás: una base creada con `create_all()` sobre los
    # modelos de ahora ya puede tenerla.
    if "aviso_pendiente" in {c["name"] for c in sa.inspect(op.get_bind()).get_columns("alerts")}:
        return
    with op.batch_alter_table("alerts") as batch:
        batch.add_column(sa.Column("aviso_pendiente", sa.JSON(none_as_null=True), nullable=True))


def downgrade() -> None:
    # Estado de trabajo de la vigilancia, como la 0010: lo que saltó y cuándo sigue en
    # `triggered_at`. Se pierde, como mucho, un correo que aún no había salido.
    with op.batch_alter_table("alerts") as batch:
        batch.drop_column("aviso_pendiente")
