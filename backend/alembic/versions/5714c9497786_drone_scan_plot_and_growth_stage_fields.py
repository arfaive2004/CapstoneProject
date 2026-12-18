"""drone_scan_plot_and_growth_stage_fields

Revision ID: 5714c9497786
Revises: 87660ac77fa1
Create Date: 2026-09-16 12:38:35.181547

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '5714c9497786'
down_revision: Union[str, Sequence[str], None] = '87660ac77fa1'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema.

    Drone scans move from a required, farmer-selected crop_id to an
    auto-detected crop against a required plot_id (a flyover targets a
    plot; the crop shown in each photo is identified by the vision
    pipeline, not chosen up front). crop_id becomes optional and is only
    populated when the detected crop matches one of the farmer's
    registered crops on that plot.
    """
    op.add_column('disease_diagnoses', sa.Column('estimated_growth_stage', sa.String(length=100), nullable=True))
    op.add_column('disease_diagnoses', sa.Column('growth_stage_confidence', sa.Float(), nullable=True))

    op.add_column('drone_scans', sa.Column('plot_id', sa.String(length=36), nullable=True))
    op.add_column('drone_scans', sa.Column('detected_crop_name', sa.String(length=100), nullable=True))
    op.add_column('drone_scans', sa.Column('detected_crop_confidence', sa.Float(), nullable=True))
    op.add_column('drone_scans', sa.Column('gps_source', sa.String(length=20), nullable=False, server_default='MANUAL'))

    # Backfill plot_id on any existing scans from their crop's plot, since
    # crop_id was mandatory before this migration so every existing row
    # has a valid crop -> plot chain to derive it from.
    op.execute(
        """
        UPDATE drone_scans
        SET plot_id = crops.plot_id
        FROM crops
        WHERE drone_scans.crop_id = crops.id
          AND drone_scans.plot_id IS NULL
        """
    )

    op.alter_column('drone_scans', 'plot_id', existing_type=sa.String(length=36), nullable=False)
    op.alter_column('drone_scans', 'crop_id', existing_type=sa.VARCHAR(length=36), nullable=True)

    op.create_index(op.f('ix_drone_scans_plot_id'), 'drone_scans', ['plot_id'], unique=False)
    op.create_foreign_key(
        'fk_drone_scans_plot_id_farm_plots', 'drone_scans', 'farm_plots', ['plot_id'], ['id']
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_constraint('fk_drone_scans_plot_id_farm_plots', 'drone_scans', type_='foreignkey')
    op.drop_index(op.f('ix_drone_scans_plot_id'), table_name='drone_scans')
    op.alter_column('drone_scans', 'crop_id', existing_type=sa.VARCHAR(length=36), nullable=False)
    op.drop_column('drone_scans', 'gps_source')
    op.drop_column('drone_scans', 'detected_crop_confidence')
    op.drop_column('drone_scans', 'detected_crop_name')
    op.drop_column('drone_scans', 'plot_id')
    op.drop_column('disease_diagnoses', 'growth_stage_confidence')
    op.drop_column('disease_diagnoses', 'estimated_growth_stage')
