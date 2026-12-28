from langsmith.utils import ContextThreadPoolExecutor

#shared threads for work the user shouldn't wait for, or that can overlap with another step.
#the context version keeps that work attached to the current langsmith trace.
background = ContextThreadPoolExecutor(max_workers=32)
