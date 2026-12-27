"""Visible chapter numbers follow volume and manuscript order, not sparse idx values."""

from sqlalchemy import and_, func, select

from db.models_core import Chapter, Volume


def ordered_chapter_index(project_ids: list[str]):
    return (
        select(
            Chapter.id, Chapter.project_id, Chapter.title, Chapter.words,
            func.row_number().over(
                partition_by=Chapter.project_id,
                order_by=(Volume.idx.asc().nulls_last(), Volume.id, Chapter.idx, Chapter.id),
            ).label("ordinal"),
        )
        .outerjoin(Volume, and_(Volume.id == Chapter.volume_id,
                               Volume.project_id == Chapter.project_id, Volume.deleted_at.is_(None)))
        .where(Chapter.project_id.in_(project_ids), Chapter.deleted_at.is_(None))
    ).subquery()
