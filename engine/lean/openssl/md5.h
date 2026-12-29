// The three MD5 calls the engine makes for file checksums, on Boost's copy of the algorithm.
#pragma once
#include <cstring>
#include <boost/uuid/detail/md5.hpp>

struct MD5_CTX { boost::uuids::detail::md5 sum; };
#ifndef MD5_DIGEST_LENGTH
#define MD5_DIGEST_LENGTH 16
#endif
inline int MD5_Init(MD5_CTX *c) { *c = MD5_CTX(); return 1; }
inline int MD5_Update(MD5_CTX *c, const void *data, std::size_t size) { c->sum.process_bytes(data, size); return 1; }
inline int MD5_Final(unsigned char *out, MD5_CTX *c)
{
    boost::uuids::detail::md5::digest_type digest;
    c->sum.get_digest(digest);
    static_assert(sizeof(digest) == MD5_DIGEST_LENGTH, "MD5 size");
    std::memcpy(out, &digest, sizeof(digest));
    return 1;
}
