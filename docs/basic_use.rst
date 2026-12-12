Basic Use
=========

Installation
------------

The first step is to install jsondiff, if you haven't already

``pip install jsondiff``

Replacing a whole value
-----------------------

The default ``compact`` syntax describes a change item by item only while the two values still
share something. Once nothing is left in common, it writes the new value as a whole replacement
so emptying a list gives the empty list::

    >>> from jsondiff import diff
    >>> diff(['a', 'b', 'c'], ['a'])
    {delete: [2, 1]}
    >>> diff(['a', 'b', 'c'], [])
    []

Both diffs patch correctly. A dict that is replaced whole is wrapped in ``replace``, because a bare
``{}`` would read as "no change"::

    >>> diff({'a': 30}, {})
    {replace: {}}

To get every removed item listed, use the ``explicit`` or ``symmetric`` syntax::

    >>> diff(['a', 'b', 'c'], [], syntax='explicit')
    {delete: [2, 1, 0]}
