"""Anonymous newspaper reader and comments. No article submission or publishing endpoint."""

import asyncio
import unicodedata

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from open_webui.makai import web_allowed
from open_webui.routers import bbs
from pydantic import Field, model_validator


class PaperRoute(bbs.BoardRoute):
    invalid = '記事の指定、検索条件、コメントの入力内容を確認してください。'
    missing = '指定した記事またはコメントがありません。'
    unavailable = '魔界ブログを利用できません。しばらくして再度お試しください。'


router = APIRouter(route_class=PaperRoute)


@router.get('/status')
async def availability(request: Request, response: Response):
    status = await bbs.availability(request, response)
    status['enabled'] = getattr(getattr(request.app.state, 'bbs', None), 'makai', None) is not None
    return status


async def public(board=Depends(bbs.public_board)):
    paper = getattr(board, 'makai', None)
    if paper is None:
        raise HTTPException(404, '魔界ブログは現在利用できません。')
    return paper


async def moderator(board=Depends(bbs.admin)):
    await public(board)
    return board


class Search(bbs.Form):
    month: str = Field(default='', pattern=r'^(?:[0-9]{4}-(?:0[1-9]|1[0-2]))?$')
    category: str = Field(default='', max_length=20)
    q: str = Field(default='', max_length=200)
    before: int = Field(default=0, ge=0, le=2**53 - 1)


class Comment(bbs.Form):
    name: str = Field(default='', max_length=40)
    body: str = Field(min_length=1, max_length=1000)
    plaintext: bool

    @model_validator(mode='after')
    def explicit(self):
        if (
            not self.plaintext
            or '\n' in self.name
            or any(unicodedata.category(c) in ('Cc', 'Cs') and c != '\n' for c in self.name + self.body)
        ):
            raise ValueError
        return self


class Settings(bbs.Form):
    enabled: bool


@router.post('/articles/search')
async def search(form: Search, paper=Depends(public)):
    return await asyncio.to_thread(paper.search, **form.model_dump())


@router.get('/articles/{article_id}')
async def article(article_id: bbs.Number, paper=Depends(public)):
    return await asyncio.to_thread(paper.article, article_id)


@router.get('/articles/{article_id}/image')
async def image(article_id: bbs.Number, paper=Depends(public)):
    image = await asyncio.to_thread(paper.picture, article_id)
    return Response(
        image, media_type='image/webp', headers={'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff'}
    )


@router.post('/articles/{article_id}/comments')
async def post(article_id: bbs.Number, form: Comment, paper=Depends(public)):
    no = await asyncio.to_thread(paper.post, article_id, form.name, form.body)
    return {'ok': True, 'no': no}


@router.get('/admin')
async def status(board=Depends(moderator)):
    return {**await asyncio.to_thread(board.makai.status), 'web': await web_allowed(board)}


@router.put('/admin')
async def configure(form: Settings, board=Depends(moderator)):
    await board.moderate(board.makai.configure, form.enabled)
    # The worker rechecks within 30 seconds. Do not reset the BBS interval.
    return await status(board)


@router.post('/admin/articles/{article_id}/delete')
async def delete_article(article_id: bbs.Number, board=Depends(moderator)):
    await board.moderate(board.makai.delete_article, article_id)
    return {'ok': True}


@router.post('/admin/comments/{comment_id}/delete')
async def delete_comment(comment_id: bbs.Number, board=Depends(moderator)):
    await board.moderate(board.makai.delete_comment, comment_id)
    return {'ok': True}
